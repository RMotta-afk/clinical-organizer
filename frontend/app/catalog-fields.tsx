import { useId } from "react";

export type CatalogEntry = [code: string, name: string, state?: string];

export type Catalog = {
  municipalities: CatalogEntry[];
  services: CatalogEntry[];
  nbs: CatalogEntry[];
  programming: {
    municipality: string;
    service_code: string;
    nbs_code: string;
    activity: { code: string; label: string };
    operation: { code: string; label: string; description: string };
    tax: { cst: string; classification: string; label: string };
  };
};

type CodeFormat = "ibge" | "national" | "nbs";

function clean(text: string) {
  return text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase().trim();
}

function formatCode(code: string, format: CodeFormat) {
  if (format === "national") return `${code.slice(0, 2)}.${code.slice(2, 4)}.${code.slice(4)}`;
  if (format === "nbs") return `${code[0]}.${code.slice(1, 5)}.${code.slice(5, 7)}.${code.slice(7)}`;
  return code;
}

export function optionLabel(entry: CatalogEntry, format: CodeFormat) {
  const [code, name, state] = entry;
  return `${name}${state ? ` / ${state}` : ""} — ${formatCode(code, format)}`;
}

export function selectedCode(
  items: CatalogEntry[], value: string, format: CodeFormat,
): string | null {
  const query = clean(value);
  if (!query) return null;
  const code = /^\d[\d.]*$/.test(query) ? query.replaceAll(".", "") : null;
  const match = items.find((item) => item[0] === code || clean(optionLabel(item, format)) === query);
  if (match) return match[0];
  const byName = items.filter((item) => clean(item[1]) === query);
  return byName.length === 1 ? byName[0][0] : null;
}

export function CatalogField({
  label, items, format, value, onChange, optional,
}: {
  label: string;
  items: CatalogEntry[];
  format: CodeFormat;
  value: string;
  onChange: (value: string) => void;
  optional?: boolean;
}) {
  const id = useId();
  const query = clean(value);
  const matches: CatalogEntry[] = [];
  if (query) {
    const words = query.split(/\s+/);
    for (const item of items) {
      const search = clean(`${optionLabel(item, format)} ${item[0]}`);
      if (words.every((word) => search.includes(word))) matches.push(item);
      if (matches.length === 24) break;
    }
  }

  return (
    <label className="field wide">
      <span>{label}</span>
      <input
        list={id}
        value={value}
        onChange={(event) => onChange(event.currentTarget.value)}
        onBlur={() => {
          const code = selectedCode(items, value, format);
          const selected = code && items.find((item) => item[0] === code);
          if (selected) onChange(optionLabel(selected, format));
        }}
        autoComplete="off"
        placeholder={format === "ibge" ? "Buscar por município, UF ou código IBGE" : "Buscar por nome ou código"}
        required={!optional}
      />
      <datalist id={id}>
        {matches.map((item) => <option key={item[0]} value={optionLabel(item, format)} />)}
      </datalist>
    </label>
  );
}
