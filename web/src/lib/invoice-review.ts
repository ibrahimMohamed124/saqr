import type { FieldBox, Finding, InvoiceDetail, InvoicePage } from "./api/contracts";

export type FindingDisplayItem = { finding: Finding; index: number };
export type FindingDisplayGroup = {
  key: string;
  rule_id: string;
  items: FindingDisplayItem[];
};

/**
 * Group R2's field-level arithmetic comparisons for presentation only.
 * Every persisted finding remains independently addressable and retains its own evidence/status.
 */
export function groupFindingsForDisplay(findings: readonly Finding[]): FindingDisplayGroup[] {
  const groups: FindingDisplayGroup[] = [];
  let arithmeticGroup: FindingDisplayGroup | undefined;

  findings.forEach((finding, index) => {
    const item = { finding, index };
    if (finding.rule_id === "R2_VAT_ARITHMETIC") {
      if (!arithmeticGroup) {
        arithmeticGroup = {
          key: "r2-vat-arithmetic",
          rule_id: finding.rule_id,
          items: [],
        };
        groups.push(arithmeticGroup);
      }
      arithmeticGroup.items.push(item);
      return;
    }
    groups.push({ key: finding.id, rule_id: finding.rule_id, items: [item] });
  });

  return groups;
}

export function pageDimensionsMatch(page: InvoicePage, width: number, height: number) {
  return width === page.width_px && height === page.height_px && width > 0 && height > 0;
}

export function findingPage(finding: Finding): number | null {
  if (finding.status !== "OPEN") return null;
  const pages = finding.boxes.map(box => box.page);
  return pages.length ? Math.min(...pages) : null;
}

/** Coordinates are relative to the original full canonical raster; no guessed locations. */
export function overlaysForPage(invoice: InvoiceDetail, pageIndex: number): { finding: Finding; box: FieldBox }[] {
  if (!invoice.pages?.some(page => page.page_index === pageIndex)) return [];
  if (invoice.status !== "READY") return [];
  return invoice.findings.filter(finding => finding.status === "OPEN").flatMap(finding =>
    finding.boxes.filter(box => box.page === pageIndex && finding.field_key !== null
      && (box.field_key === undefined || box.field_key === finding.field_key))
      .map(box => ({ finding, box })));
}
