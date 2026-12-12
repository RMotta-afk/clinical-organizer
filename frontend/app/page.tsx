"use client";

import { useEffect, useRef, useState } from "react";
import type { ReactNode, SubmitEvent } from "react";
import { CatalogField, optionLabel, selectedCode } from "./catalog-fields";
import type { Catalog } from "./catalog-fields";

type Mode = "checking" | "mock" | "restricted" | "offline";
type Notice = { kind: "success" | "error"; text: string };
type InvoiceStatus = "queued" | "processing" | "issued" | "rejected" | "needs_reconciliation";
type Submission = {
  id: string;
  dps_id: string;
  access_key: string | null;
  status: InvoiceStatus;
  failure_code: string | null;
};
type Result = { cnpj: string; submission: Submission };

const CNPJ = /^[0-9A-Z]{12}[0-9]{2}$/;
const modeText: Record<Mode, string> = {
  checking: "Verificando conexão",
  mock: "Ambiente simulado",
  restricted: "Produção Restrita",
  offline: "API indisponível",
};
const statusText: Record<InvoiceStatus, string> = {
  queued: "Na fila",
  processing: "Processando",
  issued: "Emitida",
  rejected: "Rejeitada",
  needs_reconciliation: "Aguardando conciliação",
};
const translatedErrors: Record<string, string> = {
  "Issuer not found.": "Cadastre o emissor antes de continuar.",
  "A valid issuer certificate is required.": "Envie um certificado digital válido para esse emissor.",
  "The PFX or its password is invalid.": "Não foi possível abrir o PFX. Confira o arquivo e a senha.",
  "The certificate CNPJ must match the issuer.": "O CNPJ do certificado deve ser igual ao do emissor.",
  "The certificate is outside its validity period.": "O certificado está fora do prazo de validade.",
  "The PFX must contain an RSA private key and certificate.": "Envie um PFX com certificado e chave privada RSA.",
  "Provide a PFX up to 1 MiB and its password.": "Envie um PFX de até 1 MB e informe a senha.",
  "An issuer with different settings already exists.":
    "O CNPJ já está cadastrado com outros dados. Use o cadastro existente.",
  "This idempotency key already has a different invoice.":
    "A chave de envio já foi usada com outros dados. Confira o resultado anterior.",
  "ADN did not confirm the municipal code.":
    "O ADN não confirmou o código municipal. Confira o ambiente e a competência.",
  "ADN did not find this municipal code for the competence date.":
    "O ADN não retornou o código de Programação para essa competência.",
  "Government API did not return a usable response.":
    "O ADN não respondeu à consulta. Tente novamente ou confira no Emissor Nacional.",
};

async function request<T>(path: string, method = "GET", body?: FormData | string, key?: string) {
  const headers = new Headers();
  if (typeof body === "string") headers.set("Content-Type", "application/json");
  if (key) headers.set("Idempotency-Key", key);
  let response: Response;
  try {
    response = await fetch(`/api/nfse/${path}`, { method, body, headers, cache: "no-store" });
  } catch {
    throw new Error("Falha na conexão. Tente novamente.");
  }
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => null);
  if (response.ok && data !== null) return data as T;
  const detail = data?.detail;
  if (typeof detail === "string" && Object.hasOwn(translatedErrors, detail)) {
    throw new Error(translatedErrors[detail]);
  }
  if (typeof detail === "string" && /[áãçéíóú]/i.test(detail)) throw new Error(detail);
  if (response.status === 401) throw new Error("Confira a configuração do token da API.");
  if (response.status === 422) throw new Error("Revise os dados informados e tente novamente.");
  throw new Error("Não foi possível concluir a operação. Tente novamente.");
}

function field(data: FormData, name: string) {
  return String(data.get(name) ?? "").trim();
}

function money(value: string) {
  const [whole, fraction = ""] = value.replace(",", ".").split(".");
  return `${whole.replace(/^0+(?=\d)/, "")}.${fraction.padEnd(2, "0")}`;
}

function cleanDocument(value: string) {
  return value.toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 14);
}

function formatDateInput(value: string) {
  const digits = value.replace(/[^0-9]/g, "").slice(0, 8);
  return [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4)].filter(Boolean).join("/");
}

function parseCompetenceDate(value: string) {
  const [day, month, year] = value.split("/");
  const iso = `${year}-${month}-${day}`;
  const date = new Date(`${iso}T00:00:00Z`);
  return year !== "0000" && Number.isFinite(date.valueOf()) && date.toISOString().startsWith(iso)
    ? iso
    : null;
}

function message(error: unknown) {
  return error instanceof Error ? error.message : "A operação falhou. Tente novamente.";
}

function Field({ label, children, wide }: { label: string; children: ReactNode; wide?: boolean }) {
  return <label className={wide ? "field wide" : "field"}><span>{label}</span>{children}</label>;
}

function Feedback({ notice }: { notice: Notice | null }) {
  if (!notice) return null;
  return (
    <p className={`feedback ${notice.kind}`} role={notice.kind === "error" ? "alert" : "status"}>
      {notice.text}
    </p>
  );
}

export default function Home() {
  const [mode, setMode] = useState<Mode>("checking");
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogNotice, setCatalogNotice] = useState<Notice | null>(null);
  const [cnpj, setCnpj] = useState("");
  const [issuerMunicipality, setIssuerMunicipality] = useState("");
  const [serviceMunicipality, setServiceMunicipality] = useState("");
  const [recipientMunicipality, setRecipientMunicipality] = useState("");
  const [serviceSelection, setServiceSelection] = useState("");
  const [nbsSelection, setNbsSelection] = useState("");
  const [includeOperation, setIncludeOperation] = useState(false);
  const [competenceInput, setCompetenceInput] = useState("");
  const [municipalCode, setMunicipalCode] = useState<{ cnpj: string; competence: string; code: string } | null>(null);
  const [municipalNotice, setMunicipalNotice] = useState<Notice | null>(null);
  const [fileName, setFileName] = useState("");
  const [issuerNotice, setIssuerNotice] = useState<Notice | null>(null);
  const [certificateNotice, setCertificateNotice] = useState<Notice | null>(null);
  const [invoiceNotice, setInvoiceNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<"issuer" | "certificate" | "invoice" | "status" | "municipal" | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [pollingPaused, setPollingPaused] = useState(false);
  const invoiceForm = useRef<HTMLFormElement>(null);
  const cnpjInput = useRef<HTMLInputElement>(null);
  const retryKeys = useRef(new Map<string, string>());

  async function refreshMode() {
    setMode("checking");
    try {
      const data = await request<{ mode: string }>("ready");
      setMode(data.mode === "mock" || data.mode === "restricted" ? data.mode : "offline");
    } catch {
      setMode("offline");
    }
  }

  async function refreshCatalog() {
    setCatalogNotice(null);
    try {
      setCatalog(await request<Catalog>("catalog"));
    } catch {
      setCatalogNotice({ kind: "error", text: "Não foi possível carregar os catálogos oficiais." });
    }
  }

  useEffect(() => {
    void refreshMode();
    void refreshCatalog();
  }, []);

  const municipalities = catalog?.municipalities ?? [];
  const services = catalog?.services ?? [];
  const nbs = catalog?.nbs ?? [];
  const programming = catalog?.programming;
  const serviceCode = selectedCode(services, serviceSelection, "national");
  const nbsCode = selectedCode(nbs, nbsSelection, "nbs");
  const placeOfService = selectedCode(municipalities, serviceMunicipality, "ibge");
  const isProgramming = Boolean(programming && serviceCode === programming.service_code);
  const isSaoPauloProgramming = isProgramming && placeOfService === programming?.municipality;
  const competenceDate = parseCompetenceDate(competenceInput);
  const confirmedMunicipalCode = municipalCode?.cnpj === cnpj && municipalCode.competence === competenceDate
    ? municipalCode.code
    : null;

  const issuer = result?.cnpj;
  const invoiceId = result?.submission.id;
  const status = result?.submission.status;
  useEffect(() => {
    if (!issuer || !invoiceId || (status !== "queued" && status !== "processing")) return;
    let active = true;
    let timer: number | undefined;
    const end = Date.now() + 45_000;
    async function poll() {
      try {
        const submission = await request<Submission>(`${issuer}/invoices/${invoiceId}`);
        if (!active) return;
        setResult({ cnpj: issuer!, submission });
        if (submission.status !== "queued" && submission.status !== "processing") return;
        if (Date.now() < end) timer = window.setTimeout(poll, 1400);
        else setPollingPaused(true);
      } catch {
        if (active) setPollingPaused(true);
      }
    }
    timer = window.setTimeout(poll, 1100);
    return () => { active = false; window.clearTimeout(timer); };
  }, [issuer, invoiceId, status]);

  function issuerIsValid(setNotice: (notice: Notice) => void) {
    if (CNPJ.test(cnpj)) return true;
    setNotice({ kind: "error", text: "Informe um CNPJ válido para o emissor." });
    cnpjInput.current?.focus();
    return false;
  }

  async function saveIssuer(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!issuerIsValid(setIssuerNotice)) return;
    const municipality = selectedCode(municipalities, issuerMunicipality, "ibge");
    if (!municipality) {
      setIssuerNotice({ kind: "error", text: "Selecione um município do cadastro oficial do IBGE." });
      return;
    }
    const form = new FormData(event.currentTarget);
    setIssuerNotice(null);
    setBusy("issuer");
    try {
      await request(cnpj, "PUT", JSON.stringify({
        municipality,
        municipal_registration: field(form, "municipal_registration") || null,
        series: Number(field(form, "series")),
        first_dps_number: Number(field(form, "first_dps_number")),
        simples_percentage: money(field(form, "simples_percentage")),
      }));
      setIssuerNotice({ kind: "success", text: "Emissor cadastrado." });
    } catch (error) {
      setIssuerNotice({ kind: "error", text: message(error) });
    } finally { setBusy(null); }
  }

  function applyProgrammingProfile() {
    if (!catalog) return;
    const profile = catalog.programming;
    const city = catalog.municipalities.find(([code]) => code === profile.municipality);
    const service = catalog.services.find(([code]) => code === profile.service_code);
    const detail = catalog.nbs.find(([code]) => code === profile.nbs_code);
    if (!city || !service || !detail) return;
    setIssuerMunicipality(optionLabel(city, "ibge"));
    setServiceMunicipality(optionLabel(city, "ibge"));
    setServiceSelection(optionLabel(service, "national"));
    setNbsSelection(optionLabel(detail, "nbs"));
    setIncludeOperation(true);
    setMunicipalNotice(null);
  }

  async function lookupMunicipalCode() {
    if (!issuerIsValid(setMunicipalNotice)) return;
    if (!competenceDate) {
      setMunicipalNotice({ kind: "error", text: "Informe a data de competência para consultar o ADN." });
      return;
    }
    setMunicipalNotice(null);
    setMunicipalCode(null);
    setBusy("municipal");
    try {
      const match = await request<{ code: string; label: string }>(
        `${cnpj}/programming-municipal-code`, "POST", JSON.stringify({ competence_date: competenceDate }),
      );
      setMunicipalCode({ cnpj, competence: competenceDate, code: match.code });
      setMunicipalNotice({ kind: "success", text: "Código confirmado pelo ADN para esta competência." });
    } catch (error) {
      setMunicipalNotice({ kind: "error", text: message(error) });
    } finally { setBusy(null); }
  }

  async function uploadCertificate(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!issuerIsValid(setCertificateNotice)) return;
    const form = event.currentTarget;
    const data = new FormData(form);
    const file = data.get("pfx");
    if (!(file instanceof File) || !/\.pfx$/i.test(file.name) || file.size < 1 || file.size > 1_048_576) {
      setCertificateNotice({ kind: "error", text: "Selecione um arquivo .pfx de até 1 MB." });
      return;
    }
    setCertificateNotice(null);
    setBusy("certificate");
    try {
      const info = await request<{ expires_at: string }>(`${cnpj}/certificate`, "PUT", data);
      const date = new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo" })
        .format(new Date(info.expires_at));
      form.reset();
      setFileName("");
      setCertificateNotice({ kind: "success", text: `Certificado salvo. Válido até ${date}.` });
    } catch (error) {
      setCertificateNotice({ kind: "error", text: message(error) });
    } finally { setBusy(null); }
  }

  async function sendInvoice(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!issuerIsValid(setInvoiceNotice) || result) return;
    const form = new FormData(event.currentTarget);
    const amount = money(field(form, "amount"));
    if (Number(amount) <= 0) {
      setInvoiceNotice({ kind: "error", text: "Informe um valor de serviço maior que zero." });
      return;
    }
    if (!competenceDate) {
      setInvoiceNotice({ kind: "error", text: "Informe uma data de competência válida (DD/MM/AAAA)." });
      return;
    }
    const addressCity = selectedCode(municipalities, recipientMunicipality, "ibge");
    if (!addressCity || !placeOfService || !serviceCode || (nbsSelection && !nbsCode)) {
      setInvoiceNotice({ kind: "error", text: "Selecione os municípios e os códigos nos catálogos oficiais." });
      return;
    }
    if (includeOperation && isProgramming && nbsCode !== programming?.nbs_code) {
      setInvoiceNotice({ kind: "error", text: "Selecione o NBS 1.1502.90.00 do perfil de teste para informar a operação remota." });
      return;
    }
    if (mode === "restricted" && isSaoPauloProgramming && !confirmedMunicipalCode) {
      setInvoiceNotice({ kind: "error", text: "Consulte o código municipal no ADN antes de emitir esta nota." });
      return;
    }
    const body = JSON.stringify({
      recipient_name: field(form, "recipient_name"),
      recipient_document: field(form, "recipient_document"),
      competence_date: competenceDate,
      amount,
      recipient_address: {
        municipality: addressCity,
        postal_code: field(form, "postal_code").replace("-", ""),
        street: field(form, "street"),
        number: field(form, "number"),
        district: field(form, "district"),
        complement: field(form, "complement") || null,
      },
      service_municipality: placeOfService,
      service_code: serviceCode,
      municipal_service_code: isSaoPauloProgramming ? confirmedMunicipalCode : (field(form, "municipal_service_code") || null),
      service_nbs_code: nbsCode,
      activity_code: isProgramming ? programming?.activity.code : null,
      operation_code: isProgramming && includeOperation ? programming?.operation.code : null,
      description: field(form, "description"),
    });
    const attempt = `${cnpj}:${body}`;
    const key = retryKeys.current.get(attempt) ?? crypto.randomUUID();
    retryKeys.current.set(attempt, key);
    setBusy("invoice");
    setInvoiceNotice(null);
    try {
      const submission = await request<Submission>(`${cnpj}/invoices`, "POST", body, key);
      retryKeys.current.clear();
      setPollingPaused(false);
      setResult({ cnpj, submission });
    } catch (error) {
      setInvoiceNotice({ kind: "error", text: message(error) });
    } finally { setBusy(null); }
  }

  async function refreshSubmission(reconcile = false) {
    if (!result) return;
    setBusy("status");
    setInvoiceNotice(null);
    try {
      const path = `${result.cnpj}/invoices/${result.submission.id}`;
      const submission = await request<Submission>(
        reconcile ? `${path}/reconcile` : path,
        reconcile ? "POST" : "GET",
      );
      setResult({ cnpj: result.cnpj, submission });
      if (reconcile && submission.status === "needs_reconciliation") {
        setInvoiceNotice({ kind: "error", text: "A SEFIN ainda não confirmou a emissão. Consulte novamente mais tarde." });
      }
    } catch (error) {
      setInvoiceNotice({ kind: "error", text: message(error) });
    } finally { setBusy(null); }
  }

  function startNewInvoice() {
    invoiceForm.current?.reset();
    setResult(null);
    setInvoiceNotice(null);
    setPollingPaused(false);
    setRecipientMunicipality("");
    setCompetenceInput("");
    setMunicipalNotice(null);
  }

  return (
    <>
      <header className="app-header">
        <div className="app-header-inner">
          <span className="brand">Clinical Organizer</span>
          <div className="connection">
            <p className={`mode ${mode}`} role="status">{modeText[mode]}</p>
            {mode === "offline" && <button className="text-button" onClick={refreshMode}>Reconectar</button>}
          </div>
        </div>
      </header>
      <main className="workspace">
        <div className="page-heading">
          <h1>Emissão de NFS-e</h1>
          <p>Configure o emissor, envie o certificado digital e preencha os dados da nota fiscal de serviço.</p>
          {catalog && <button className="text-button profile-action" onClick={applyProgrammingProfile} disabled={busy !== null || result !== null}>Preencher teste de Programação em São Paulo</button>}
          <Feedback notice={catalogNotice} />
          {catalogNotice && <button className="text-button" onClick={refreshCatalog}>Recarregar catálogos</button>}
        </div>
        <div className="workspace-grid">
          <div className="setup">
            <section aria-labelledby="issuer-heading" className="setup-section">
              <h2 id="issuer-heading">Emissor</h2>
              <Field label="CNPJ do emissor">
                <input
                  ref={cnpjInput}
                  value={cnpj}
                  placeholder="14 caracteres, sem pontuação"
                  autoComplete="off"
                  disabled={busy !== null}
                  onChange={(event) => {
                    setCnpj(cleanDocument(event.currentTarget.value));
                    setIssuerNotice(null);
                    setCertificateNotice(null);
                  }}
                />
              </Field>
              <details>
                <summary>Cadastrar emissor</summary>
                <form className="setup-fields" onSubmit={saveIssuer}>
                  <CatalogField label="Município do emissor (IBGE)" items={municipalities} format="ibge"
                    value={issuerMunicipality} onChange={setIssuerMunicipality} />
                  <Field label="Inscrição municipal (opcional)" wide>
                    <input name="municipal_registration" maxLength={15} />
                  </Field>
                  <Field label="Série da DPS">
                    <input name="series" type="number" min={1} max={99999} defaultValue={1} required />
                  </Field>
                  <Field label="Primeiro número">
                    <input name="first_dps_number" type="number" min={1} max={999999999999999} defaultValue={1} required />
                  </Field>
                  <Field label="Alíquota do Simples Nacional (%)" wide>
                    <input name="simples_percentage" inputMode="decimal" pattern="[0-9]{1,3}([.,][0-9]{1,2})?" placeholder="Ex.: 6,00" required />
                  </Field>
                  <button className="secondary wide" disabled={busy !== null}>{busy === "issuer" ? "Salvando…" : "Salvar emissor"}</button>
                </form>
              </details>
              <Feedback notice={issuerNotice} />
            </section>
            <section aria-labelledby="certificate-heading" className="setup-section">
              <h2 id="certificate-heading">Certificado digital</h2>
              <form className="certificate-form" onSubmit={uploadCertificate} autoComplete="off">
                <label className="field">
                  <span>Arquivo .pfx</span>
                  <span className="file-picker">
                    <input type="file" name="pfx" accept=".pfx,application/x-pkcs12" required
                      onChange={(event) => setFileName(event.currentTarget.files?.[0]?.name ?? "")} />
                    <span className="file-button" aria-hidden="true">Selecionar</span>
                    <span className="file-name">{fileName || "Até 1 MB"}</span>
                  </span>
                </label>
                <Field label="Senha do certificado">
                  <input name="password" type="password" autoComplete="off" maxLength={1024} required />
                </Field>
                <button className="secondary" disabled={busy !== null}>{busy === "certificate" ? "Enviando…" : "Salvar certificado"}</button>
              </form>
              <Feedback notice={certificateNotice} />
            </section>
          </div>
          <section aria-labelledby="invoice-heading" className="invoice-sheet">
            <div className="invoice-header">
              <h2 id="invoice-heading">Dados da nota</h2>
            </div>
            <form ref={invoiceForm} onSubmit={sendInvoice}>
              <fieldset disabled={result !== null || busy !== null}>
                <legend>Tomador do serviço</legend>
                <div className="form-grid recipients">
                  <Field label="Nome ou razão social">
                    <input name="recipient_name" maxLength={150} required />
                  </Field>
                  <Field label="CPF ou CNPJ">
                    <input name="recipient_document" pattern="[0-9]{11}|[0-9A-Z]{12}[0-9]{2}" autoComplete="off" required
                      onChange={(event) => { event.currentTarget.value = cleanDocument(event.currentTarget.value); }} />
                  </Field>
                </div>
              </fieldset>
              <fieldset disabled={result !== null || busy !== null}>
                <legend>Endereço do tomador</legend>
                <div className="form-grid">
                  <Field label="CEP">
                    <input name="postal_code" inputMode="numeric" autoComplete="postal-code" pattern="[0-9]{5}-?[0-9]{3}" maxLength={9} placeholder="00000-000" required />
                  </Field>
                  <Field label="Número">
                    <input name="number" maxLength={60} required />
                  </Field>
                  <Field label="Logradouro" wide>
                    <input name="street" maxLength={255} required />
                  </Field>
                  <Field label="Bairro">
                    <input name="district" maxLength={60} required />
                  </Field>
                  <Field label="Complemento (opcional)">
                    <input name="complement" maxLength={156} />
                  </Field>
                  <CatalogField label="Município do tomador (IBGE)" items={municipalities} format="ibge"
                    value={recipientMunicipality} onChange={setRecipientMunicipality} />
                </div>
              </fieldset>
              <fieldset disabled={result !== null || busy !== null}>
                <legend>Serviço prestado</legend>
                <div className="form-grid">
                  <CatalogField label="Serviço prestado (código nacional)" items={services} format="national"
                    value={serviceSelection} onChange={(value) => {
                      setServiceSelection(value);
                      if (selectedCode(services, value, "national") !== programming?.service_code) setIncludeOperation(false);
                    }} />
                  <CatalogField label="Município da prestação (IBGE)" items={municipalities} format="ibge"
                    value={serviceMunicipality} onChange={setServiceMunicipality} />
                  <Field label="Data de competência" wide>
                    <input name="competence_date" inputMode="numeric" placeholder="DD/MM/AAAA"
                      maxLength={10} pattern="[0-9]{2}/[0-9]{2}/[0-9]{4}" required
                      value={competenceInput}
                      onChange={(event) => {
                        setCompetenceInput(formatDateInput(event.currentTarget.value));
                        setMunicipalNotice(null);
                      }} />
                  </Field>
                  {isSaoPauloProgramming ? (
                    <div className="field wide">
                      <label htmlFor="municipal-programming-code">Código municipal</label>
                      <div className="municipal-row">
                        <input id="municipal-programming-code" value={confirmedMunicipalCode ? `Programação — ${confirmedMunicipalCode}` : ""} readOnly placeholder="Consultar Produção Restrita" />
                        <button type="button" className="secondary" onClick={lookupMunicipalCode} disabled={busy !== null || mode !== "restricted"}>{busy === "municipal" ? "Consultando…" : "Consultar no ADN"}</button>
                      </div>
                      <Feedback notice={municipalNotice} />
                    </div>
                  ) : (
                    <Field label="Código municipal (opcional)" wide>
                      <input name="municipal_service_code" inputMode="numeric" pattern="[0-9]{3}" maxLength={3} />
                    </Field>
                  )}
                  <CatalogField label="Detalhamento do serviço (NBS)" items={nbs} format="nbs"
                    value={nbsSelection} onChange={setNbsSelection} optional />
                  {isProgramming && programming && (
                    <div className="programming-profile wide">
                      <p><strong>Característica da atividade</strong><br />{programming.activity.label} · 6201-5/01</p>
                      <label className="operation-choice">
                        <input type="checkbox" checked={includeOperation} onChange={(event) => setIncludeOperation(event.currentTarget.checked)} />
                        <span>Informar operação remota (indOP {programming.operation.code})</span>
                      </label>
                      {includeOperation && <p>Serviço pago, com tomador e destinatário no Brasil. CST {programming.tax.cst} · cClassTrib {programming.tax.classification}.</p>}
                    </div>
                  )}
                  <Field label="Descrição do serviço" wide>
                    <textarea name="description" rows={3} maxLength={2000} required />
                  </Field>
                </div>
              </fieldset>
              <div className="invoice-footer">
                <Field label="Valor do serviço">
                  <span className="currency-value">
                    <span aria-hidden="true">R$</span>
                    <input name="amount" aria-label="Valor do serviço em reais" inputMode="decimal" pattern="[0-9]{1,13}([.,][0-9]{1,2})?" placeholder="0,00" required disabled={result !== null || busy !== null} />
                  </span>
                </Field>
                {!result && <button className="primary" disabled={busy !== null}>{busy === "invoice" ? "Enviando…" : "Enviar NFS-e"}</button>}
              </div>
            </form>
            {result && (
              <div className="submission">
                <div aria-live="polite">
                  <h3>{statusText[result.submission.status]}</h3>
                  <dl>
                    <div><dt>DPS</dt><dd>{result.submission.dps_id}</dd></div>
                    {result.submission.access_key && <div><dt>Chave de acesso</dt><dd>{result.submission.access_key}</dd></div>}
                    {result.submission.failure_code && result.submission.status === "rejected" &&
                      <div><dt>Código</dt><dd>{result.submission.failure_code}</dd></div>}
                  </dl>
                  {pollingPaused && (status === "queued" || status === "processing") &&
                    <p>Atualize o status para consultar o resultado mais recente.</p>}
                </div>
                <div className="submission-actions">
                  {status === "issued" && <a className="secondary" href={`/api/nfse/${result.cnpj}/invoices/${result.submission.id}/xml`} download>Baixar XML</a>}
                  {status === "needs_reconciliation" ? (
                    <button className="secondary" disabled={busy !== null} onClick={() => refreshSubmission(true)}>
                      {busy === "status" ? "Consultando…" : "Consultar na SEFIN"}
                    </button>
                  ) : (status === "queued" || status === "processing") && (
                    <button className="secondary" disabled={busy !== null} onClick={() => refreshSubmission()}>
                      {busy === "status" ? "Consultando…" : "Atualizar status"}
                    </button>
                  )}
                  {(status === "issued" || status === "rejected") &&
                    <button className="text-button" onClick={startNewInvoice}>Preencher nova nota</button>}
                </div>
              </div>
            )}
            <Feedback notice={invoiceNotice} />
          </section>
        </div>
      </main>
    </>
  );
}
