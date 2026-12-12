import logging
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from lxml import etree
from signxml.exceptions import SignXMLException

from clinical_organizer.credentials import Credential, CredentialVault, InvalidCertificate
from clinical_organizer.database import Conflict, Store
from clinical_organizer.dps import InvoiceInput, IssuerProfile, sign_dps
from clinical_organizer.gateway import Gateway, Rejected, UpstreamError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Service:
    store: Store
    vault: CredentialVault
    gateway: Gateway
    schema: etree.XMLSchema | None

    def credential(self, cnpj: str, certificate_id: UUID | None = None) -> Credential:
        try:
            return self.vault.open(self.store.certificate(cnpj, certificate_id), cnpj)
        except InvalidTag:
            raise UpstreamError("The server could not unlock the issuer credential.") from None

    def process_one(self) -> bool:
        job = self.store.claim()
        if job is None:
            return False
        invoice_id, cnpj = job["id"], job["cnpj"]
        log.info("Preparing submission %s", invoice_id)
        try:
            credential = self.credential(cnpj, job["certificate_id"])
            xml = sign_dps(
                IssuerProfile.model_validate(job["profile"]),
                cnpj,
                job["dps_number"],
                InvoiceInput.model_validate(job["payload"]),
                credential,
                self.schema,
            )
        except (Conflict, InvalidCertificate, UpstreamError):
            self.store.finish(invoice_id, None, "rejected", "credential_unavailable")
            return True
        except (ValueError, SignXMLException, etree.LxmlError):
            self.store.finish(invoice_id, None, "rejected", "invalid_dps")
            return True

        if not self.store.save_signed(invoice_id, xml):
            return True
        try:
            result = self.gateway.issue(job["dps_id"], xml, credential)
        except Rejected as error:
            self.store.finish(invoice_id, None, "rejected", error.code)
        except UpstreamError:
            self.store.finish(invoice_id, None, "needs_reconciliation", "outcome_unknown")
        else:
            self.store.finish(invoice_id, result, "issued")
        return True

    def reconcile(self, cnpj: str, invoice_id: UUID) -> dict:
        invoice = self.store.submission(cnpj, invoice_id)
        if invoice["status"] == "issued":
            return invoice
        if invoice["status"] != "needs_reconciliation":
            raise Conflict("Only an uncertain submission can be reconciled.")
        result = self.gateway.reconcile(invoice["dps_id"], self.credential(cnpj))
        if result is not None:
            self.store.finish(invoice_id, result, "issued")
        return self.store.submission(cnpj, invoice_id)

    def sync(self, cnpj: str) -> dict[str, int]:
        cursor = self.store.sync_cursor(cnpj)
        batch = self.gateway.fetch(cnpj, cursor, self.credential(cnpj))
        batch = [document for document in batch if document.nsu > cursor]
        saved, next_nsu = self.store.save_batch(cnpj, cursor, batch)
        return {"saved": saved, "last_nsu": next_nsu}
