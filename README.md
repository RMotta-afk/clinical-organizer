# Clinical Organizer

A Python 3.13 FastAPI service for Brazil's national NFS-e system. The Docker image runs the API, a submission worker, and database migrations as separate commands. PostgreSQL stores the issuer profiles, encrypted certificates, submissions, and ADN batches.

## Run the first test

Install uv and Docker Compose, then run these commands from the repository root.

```sh
uv run --locked clinical-organizer init-env
docker compose up --build -d --wait
```

`init-env` creates the local `.env` once. Keep its encryption key separately from any database backup so credentials can be recovered after a restore. Compose binds the API to loopback. Open <http://127.0.0.1:8000/docs> and authorize with the `NFSE_API_TOKEN` in `.env`.

The default stack uses **mock mode**. It still validates the PFX and password, encrypts both into PostgreSQL, signs a real DPS, and saves the worker result. The SEFIN and ADN responses contain synthetic documents. Check `GET /readyz` for the active mode.

### Use the web form

With the Docker stack running, start the [Next.js frontend](frontend/README.md) from the repository root.

```sh
npm --prefix frontend ci
npm --prefix frontend run dev
```

Open <http://127.0.0.1:3000> to set up the issuer, upload the certificate, or submit an invoice. The Next.js server reads the API token from the project's `.env`.

Run the full automated mock workflow with the stack running. The test creates a disposable issuer and generates its certificate in memory.

```powershell
$env:NFSE_API_TOKEN = (Get-Content .env | Select-String '^NFSE_API_TOKEN=').Line.Split('=', 2)[1]
$env:NFSE_TEST_BASE_URL = 'http://127.0.0.1:8000'
uv run --locked pytest
```

On Bash, run `set -a; . ./.env; set +a`, then `NFSE_TEST_BASE_URL=http://127.0.0.1:8000 uv run --locked pytest`. GitHub Actions runs this workflow with PostgreSQL, the Docker image, and the Ruff hooks.

## API sequence

All fiscal routes are under `/api/v1/nfse/issuers/{cnpj}` and use bearer authentication. The first workflow uses one operator token for the local stack.

| Method and path suffix | What it does |
| --- | --- |
| `PUT` at the base URL | Register the issuer profile. Set the municipality, series, first available DPS number, and applicable Simples percentage. |
| `PUT /certificate` | Upload multipart fields `pfx` and `password`. A successful upload activates that version and returns its metadata. |
| `POST /invoices` | Queue structured invoice data. Send an `Idempotency-Key` header. The `202` response includes the polling URL in `Location`. |
| `GET /invoices/{id}` | Read the status, DPS ID, and access key when issued. |
| `GET /invoices/{id}/xml` | Download the issued XML. |
| `POST /invoices/{id}/reconcile` | Look up an uncertain result at SEFIN without submitting again. |
| `POST /sync` | Fetch and save the next ADN batch. Repeat to process additional batches. |
| `GET /documents` | List synced documents. Use `after` and `limit` to page by NSU. |
| `GET /documents/{nsu}` | Download a synced document as XML. |

The invoice body provides `recipient_document`, `recipient_name`, `service_municipality`, `service_code`, `amount`, `description`, and `competence_date` (YYYY-MM-DD), plus `municipal_service_code` when applicable. Swagger shows the full issuer and invoice schemas. The sample workflow covers a regular service invoice for a Simples Nacional ME/EPP provider with taxable ISS and no ISS withholding. Confirm the issuer's applicable settings and use an available DPS series and starting number.

## Test against Brazil's restricted environment

Download and extract the [official homologation XSD bundle](https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/producao-restrita). Put `DPS_v1.01.xsd` and its companion files in `.nfse-schemas/`, or set `NFSE_XSD_DIR` to another directory containing the bundle. Start the restricted configuration.

```sh
docker compose -f compose.yaml -f compose.restricted.yaml up --build -d --wait
```

Check that `GET /readyz` reports `restricted`. Register the test issuer and upload its A1 PFX and password. The app validates the signed DPS against the mounted XSD before it calls SEFIN, and uses the same certificate for ADN. Credentials, invoice state, and NSU cursors are scoped to the selected mode. ADN distribution may lag after issuance, so the issued XML is available through the SEFIN result independently of the ADN sync.

### São Paulo programming test

In the web form, choose **Preencher teste de Programação em São Paulo**. It fills the municipality (`3550308`), national service (`010201`), and requested software-development NBS (`1.1502.90.00`). The activity is CNAE `6201-5/01`. The optional IBS/CBS test profile uses `indOP 100301` for a paid domestic remote operation, with the recipient as the final destination, and `CST 000 / cClassTrib 000001` from the published correlation. Use it when these test assumptions match the intended operation.

Fill the recipient's address and the date of competence. **Consultar no ADN** uses the uploaded A1 certificate to check the São Paulo municipal candidate `01.02.01.001` for that date in Produção Restrita. The form only inserts the three-digit suffix if the ADN returns parameters for that exact code. The CNAE is saved with the submission for reference, as the DPS does not have a CNAE element for this field.

The app serves its catalog snapshot from `GET /api/v1/nfse/catalog`. It was extracted from the NFS-e Annexes B, VII, and VIII and the IBGE municipality and CNAE services. To refresh the versioned sources, run `uv run --with openpyxl python scripts/import_nfse_catalog.py` with curl installed.

If the submission status is `needs_reconciliation`, use the reconciliation endpoint and keep the original invoice ID. An unresolved lookup stays in that state for another lookup. Reusing the original idempotency key returns the same submission.

Use `docker compose down` to stop the mock stack while preserving PostgreSQL data. Use the same two `-f` arguments when stopping the restricted configuration.

### Troubleshoot Docker startup

On Windows, run `docker desktop start` if Compose reports that the `dockerDesktopLinuxEngine` pipe is missing. Once Docker is running, check the service states and recent logs.

```sh
docker compose ps -a
docker compose logs --tail 50 db migrate api worker
```

For Produção Restrita, include `-f compose.yaml -f compose.restricted.yaml` after `docker compose`. If Docker reports a missing schema mount, extract the official bundle into `.nfse-schemas/` or correct `NFSE_XSD_DIR` before rerunning `up`.
