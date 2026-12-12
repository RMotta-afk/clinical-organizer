import secrets
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from clinical_organizer.catalog import catalog
from clinical_organizer.credentials import MAX_PFX_BYTES, load_credential
from clinical_organizer.dps import CNPJ_PATTERN, InvoiceInput, IssuerProfile
from clinical_organizer.service import Service

bearer = HTTPBearer(auto_error=False)


def require_token(
    request: Request,
    provided: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    expected = request.app.state.api_token
    if provided is None or not secrets.compare_digest(
        provided.credentials.encode("utf-8"), expected.encode("utf-8")
    ):
        raise HTTPException(401, "Invalid API token.", headers={"WWW-Authenticate": "Bearer"})


def get_service(request: Request) -> Service:
    return request.app.state.service


IssuerCnpj = Annotated[str, Path(pattern=CNPJ_PATTERN)]
Nsu = Annotated[int, Path(gt=0, lt=2**63)]
AppService = Annotated[Service, Depends(get_service)]
SubmissionKey = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")]

router = APIRouter(
    prefix="/nfse/issuers",
    tags=["NFS-e"],
    dependencies=[Depends(require_token)],
)
catalog_router = APIRouter(prefix="/nfse", tags=["NFS-e"])


@catalog_router.get("/catalog")
def official_catalog() -> dict:
    return catalog()


class MunicipalLookup(BaseModel):
    competence_date: date


class CertificateInfo(BaseModel):
    id: UUID
    fingerprint: str
    expires_at: datetime


class SubmissionInfo(BaseModel):
    id: UUID
    status: Literal["queued", "processing", "issued", "rejected", "needs_reconciliation"]
    dps_id: str
    access_key: str | None
    failure_code: str | None
    created_at: datetime


class DocumentInfo(BaseModel):
    nsu: int
    kind: str
    access_key: str


def xml_attachment(xml: bytes, name: str) -> Response:
    return Response(
        xml,
        media_type="application/xml",
        headers={
            "Content-Disposition": f'attachment; filename="{name}.xml"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/{cnpj}", status_code=204)
def register_issuer(cnpj: IssuerCnpj, profile: IssuerProfile, service: AppService) -> None:
    service.store.create_issuer(cnpj, profile)


@router.put("/{cnpj}/certificate", response_model=CertificateInfo)
def upload_certificate(
    cnpj: IssuerCnpj,
    pfx: Annotated[UploadFile, File(description="Password-protected PKCS#12 file")],
    password: Annotated[str, Form(min_length=1, max_length=1024)],
    service: AppService,
) -> dict:
    credential = load_credential(pfx.file.read(MAX_PFX_BYTES + 1), password.encode(), cnpj)
    return service.store.rotate_certificate(
        cnpj,
        service.vault.seal(credential, cnpj),
        credential.fingerprint,
        credential.certificate.not_valid_after_utc,
    )


@router.post("/{cnpj}/programming-municipal-code")
def programming_municipal_code(
    cnpj: IssuerCnpj,
    lookup: MunicipalLookup,
    service: AppService,
) -> dict:
    code = service.gateway.programming_municipal_code(
        lookup.competence_date, service.credential(cnpj)
    )
    if code is None:
        raise HTTPException(404, "ADN did not find this municipal code for the competence date.")
    return {"code": code, "label": "Programação"}


@router.post("/{cnpj}/invoices", response_model=SubmissionInfo, status_code=202)
def enqueue(
    cnpj: IssuerCnpj,
    invoice: InvoiceInput,
    idempotency_key: SubmissionKey,
    response: Response,
    service: AppService,
) -> dict:
    submission = service.store.enqueue(cnpj, idempotency_key, invoice)
    response.headers["Location"] = f"/api/v1/nfse/issuers/{cnpj}/invoices/{submission['id']}"
    return submission


@router.get("/{cnpj}/invoices/{invoice_id}", response_model=SubmissionInfo)
def submission(cnpj: IssuerCnpj, invoice_id: UUID, service: AppService) -> dict:
    return service.store.submission(cnpj, invoice_id)


@router.get("/{cnpj}/invoices/{invoice_id}/xml", response_class=Response)
def invoice_xml(cnpj: IssuerCnpj, invoice_id: UUID, service: AppService) -> Response:
    invoice = service.store.submission(cnpj, invoice_id)
    if invoice["invoice_xml"] is None:
        raise HTTPException(404, "The issued invoice XML is not available.")
    return xml_attachment(invoice["invoice_xml"], str(invoice_id))


@router.post("/{cnpj}/invoices/{invoice_id}/reconcile", response_model=SubmissionInfo)
def reconcile(cnpj: IssuerCnpj, invoice_id: UUID, service: AppService) -> dict:
    return service.reconcile(cnpj, invoice_id)


@router.post("/{cnpj}/sync")
def sync(cnpj: IssuerCnpj, service: AppService) -> dict[str, int]:
    return service.sync(cnpj)


@router.get("/{cnpj}/documents", response_model=list[DocumentInfo])
def documents(
    cnpj: IssuerCnpj,
    service: AppService,
    after: Annotated[int, Query(ge=0, lt=2**63)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[dict]:
    return service.store.documents(cnpj, after, limit)


@router.get("/{cnpj}/documents/{nsu}", response_class=Response)
def document(cnpj: IssuerCnpj, nsu: Nsu, service: AppService) -> Response:
    return xml_attachment(service.store.document(cnpj, nsu), str(nsu))
