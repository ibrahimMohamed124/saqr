# 03 — Frontend and product experience

> **Design basis:** The approved product flow, Saqr character contract, and current frontend requirements. Keep implementation aligned with the client-recipient and client-forwarded supplier-note boundaries in the related reporting documents.

## Approved screen flow

| Step | Screen | Primary UI | Key data/state |
|---|---|---|---|
| 1 | **Welcome** | Saqr wave; Start scanning; Try demo batch | Welcome/demo actions |
| 2 | **Choose client** | Client name; recent clients; create-client entry | Client list and selected client |
| 3 | **Scan** | Live camera viewfinder, scan frame/line, VAT-at-risk counter, shutter, PDF upload | Camera stream/permission, batch ID, files, progress |
| 3b | **Camera blocked** | How to re-enable camera; upload instead | Permission/unsupported-camera reason and upload fallback |
| 4 | **Batch in progress** | Progress bar, live counter, invoice rows with ready/checking/waiting/needs-review/failed states and retry | Batch summary and per-invoice lifecycle states |
| 5 | **Invoice detail** | Field highlights, Saqr line/voice, findings and evidence | Invoice DTO, findings, confirmed boxes, facts, trace, locale and mood |
| 5b | **Needs review** | Why source evidence was unreliable (for example, unreadable or conflicting readings); retake or check by hand | Validation warnings and safe recovery actions |
| 6 | **Batch results** | Risk-sorted list, filters, total VAT at risk | Batch summary, invoice statuses, severities and totals |
| 7 | **Report to client** | Client finance contact; problem invoices grouped by supplier | Client contact details, eligible findings, report generation state |
| 8 | **WhatsApp to client** | Summary preview plus forward-ready supplier notes; EN/AR; WhatsApp, Copy, email | `ClientReport`, `SupplierNote[]`, client WhatsApp/email contacts |

The supplier is not the destination of screen 8. The WhatsApp action is addressed to the **client's finance contact**. Supplier notes are displayed as forward-ready content for the client to pass on.

## Shared visual layout

All product screens follow [24 — UI layout standards](24-ui-layout-standards.md) and [25 — visual language](25-visual-language.md). Common content edges, contained illustrations and the shared header/main/footer grid supersede the prototype's edge cropping after user review. Visual approval is separate from merge/CI status.

## Suggested frontend structure

This is the intended structure under the actual top-level `web/` project root. Use the client-report route and components; do not retain a supplier-addressed messaging flow.

```text
web/src/
  app/
    page.tsx                              # Welcome
    clients/
      page.tsx                            # Choose client / recent clients
      new/page.tsx                        # Add client and finance contact details
    batches/[batchId]/
      scan/page.tsx                       # Live viewfinder and upload
      page.tsx                            # Batch progress / results entry
      report/page.tsx                     # Report to client (replaces messages/page.tsx)
    invoices/[invoiceId]/page.tsx         # Invoice detail / needs-review state
  components/
    saqr/Saqr.tsx
    invoice/InvoiceViewer.tsx
    invoice/FieldOverlay.tsx
    batch/RiskCounter.tsx
    batch/ProcessingStatus.tsx
    report/ClientReport.tsx                # replaces messages/SupplierMessageCard.tsx
    report/SupplierNote.tsx
  lib/
    api/                              # existing typed API boundary, mock and queries
    format-money.ts
    locale.ts
```

Required route/component names:

- `batches/[batchId]/messages/page.tsx` → `batches/[batchId]/report/page.tsx`.
- Add `clients/new/page.tsx` (and a client-selection/recent-clients screen).
- `messages/SupplierMessageCard.tsx` → `report/ClientReport.tsx` plus `report/SupplierNote.tsx`.

The paths above are a target design, not a claim that these screens exist in the current repository snapshot. Task 3.01b rebuilds the welcome screen using the visual language in 25, existing shell/header/skip link and button primitives, a reusable character stage, illustrative verdict stickers, and gold-circle primary CTA. Wave artwork and decorative motion are provisional; Phase 7 owns final clay artwork and full mood/animation support. Example stickers are not real invoice findings; language switching is disabled until implemented. Start scanning links to /clients (3.02–3.03/3.05); Try demo batch creates a dedicated demo client/batch and loads prepared invoices through the existing API (3.04); it navigates to the canonical batch progress route. Choose client provides a name filter, recent clients, explicit selection and a create-client route with optional finance contact. Open camera requires a validated selected client; 4.01–4.03 explicitly creates a batch and navigates to `/batches/[batchId]/scan`. The scanner reads the batch before opening the camera; no automatic creation on refresh. No backend calls occur on Welcome render; the explicit demo action initiates client/batch/demo mutations. The canonical batch screen reads the API summary and polls until terminal/error. Phase 5 renders active progress and risk-sorted terminal results with accessible filters, explicit review/failed/unknown amount states and guarded same-invoice retry (server retryable flag required; live contract pending). Phase 6 adds canonical invoice detail navigation and confirmed page overlays; report navigation and final character artwork remain Phase 8 and 7 respectively. See [Welcome rebuild](plans/tasks/3.01b-welcome-rebuild.md) and [Client setup](plans/tasks/3.02-3.03-3.05-client-setup.md) for validation status.

## Client-state and refresh behaviour

- **Server state:** clients, batches, invoices, findings, traces, reports and supplier notes belong in a query cache. Use the installed TanStack Query foundation in `web/src/lib/api/queries.ts`; see [20](20-query-state.md).
- Invalidate/refetch after client creation, upload, finding acceptance, report generation or a report status update. Client selection is transient UI state, stored as a client ID in the URL and revalidated against the query result on refresh; selection alone makes no server mutation. Mock reset can invalidate a selection; explain and require reselection. No browser storage of finance contact details.
- **Transient local state:** camera permission/stream, selected files, active invoice, report language, expanded trace, copied-note feedback and animation state.
- Poll batch summary only while at least one invoice is non-terminal. Stop after all invoices are `READY`, `NEEDS_MANUAL_REVIEW` or `FAILED`, or on query error/empty batch; invalidate after successful relevant mutations.
- The VAT-at-risk counter displays the API-computed amount. The browser may animate the value transition but must not calculate legal/risk totals.
- Keep the generated client report and each supplier note distinct in UI state. Copying a supplier note must not mark the entire client report as copied unless the chosen API contract explicitly says so.

## Camera and upload behaviour

- The UI prototype prefers a live viewfinder implemented with `getUserMedia`, with a visible scan frame and animated scan line. This is the preferred demo experience, subject to mobile-browser validation.
- Keep PDF upload available on the scan screen even when the camera works.
- If permission is denied, the API/browser cannot supply a camera stream, or a target mobile browser behaves unreliably, show the dedicated `Camera blocked` state with short re-enable steps and the upload alternative.
- Use the live viewfinder for the demo, with a native camera-picker fallback (`<input type="file" accept="image/*" capture="environment">` or equivalent JSX attributes) if target mobile-browser support is unreliable. See the validation risk in [`08-delivery-and-open-decisions.md`](08-delivery-and-open-decisions.md).

- Implemented in 4.01–4.03: request rear-preferred video only (no audio), muted inline preview, full-frame JPEG capture, release tracks on exit/hidden page/ended track/late permission, retry explicitly, show permission-specific blocked/paused states. The native picker and regular file chooser stage actual files locally with preview/removal. Staging is transient until the explicit upload action; explicit back confirms discard and browser refresh warning is best-effort. The API-owned VAT counter and existing server count remain distinct from local captures. 4.04–4.06 adds Start checking: prepare photos sequentially (orientation-aware raster decode, max edge 2400px, JPEG quality .92/PNG; PDF unchanged), validate fresh count, submit one multipart request, require complete receipt before navigating. Freeze editing while preparing/uploading; retain drafts on pre-write failure, expose read-only batch on unconfirmed write and never blindly retry. One file represents one invoice record, including a multi-page single-invoice PDF; split different invoices into separate files. Server atomic cap, file limits and B.05 recovery remain open; physical-device acceptance remains 4.08/9.03. See [camera task plan](plans/tasks/4.01-4.03-live-camera.md).

## Saqr component contract

Example usage:

```tsx
<Saqr mood="alarmed" size={128} />
```

Conceptual contract:

```ts
type SaqrMood =
  | "calm"
  | "thinking"
  | "suspicious"
  | "alarmed"
  | "talking"
  | "blink"
  | "celebrate"
  | "wave";

interface SaqrProps {
  mood: SaqrMood;
  size?: number;
  line?: string; // checked, localized line supplied by trusted API/UI state
}
```

| Mood | Trigger | Required visual treatment |
|---|---|---|
| `calm` | A single invoice passes the configured checks / neutral settled state | Slow breathing bob; green clear indicator where appropriate |
| `thinking` | Extraction or agent investigation is running | Head tilt; animated thinking/tool-call treatment |
| `suspicious` | Medium-risk finding is the worst outstanding result | Amber `?` bubble; narrowed eyes / concerned posture |
| `alarmed` | Any high-risk finding is present | Red `!` bubble and puffed red crest; short reaction toward a confirmed box when available |
| `talking` | Saqr's checked line is being spoken | Mouth-open/mouth-closed animation synchronized with audio |
| `blink` | Idle animation every few seconds | Brief blink; must not override a higher-priority task/risk mood for a meaningful duration |
| `celebrate` | The whole batch is all clear | Positive celebration reaction; use only when every relevant invoice is clear (not merely one clear invoice) |
| `wave` | Welcome screen | Greeting wave |

Mood changes cross-fade in approximately 200 ms. `talking` is part of the mood enum, not a separate risk level. Idle `blink` is a transient animation and should restore the underlying mood. The exact priority for overlapping states should be implemented consistently: high-risk alarmed, medium-risk suspicious, active processing thinking, all-clear batch celebrate, welcome wave, otherwise calm; talking/blink are short-lived presentation states. The drawn falcon in the prototype is a placeholder, not final artwork.

### Character artwork and animation

- Use one approved original 3D clay-style falcon base image.
- Mood variants should be transparent PNGs aligned to the same body position; include mouth-open/mouth-closed frames for `talking`.
- Include distinct suspicious and alarmed treatments: amber question bubble versus red exclamation bubble plus puffed red crest.
- Include welcome wave, all-clear celebrate, and a lightweight idle blink animation.
- Saqr's mood visualizes deterministic invoice/batch state; it is not an independent tax judgement.

## Field-overlay coordinate contract

- Store boxes in normalized page coordinates: `x`, `y`, `width`, `height` each relative to the page, in the 0.0–1.0 range.
- Include `page` index and `field_key` with each box.
- Camera captures, selected photos and uploaded PDFs must all use the same canonical-page viewer and field-overlay contract. The live viewfinder scan guide is decorative, not a detected issue. After extraction and deterministic checking, the invoice detail screen displays confirmed findings on the exact stored canonical page, including navigation to a finding's page on multi-page invoices. No input-source-specific overlay pipeline.
- For PDFs, use one consistent page-rendering strategy; OCR and UI overlay must use matching page dimensions. I.03 owns canonical page conversion/storage; A.02 produces field geometry; 6.02–6.03 render the viewer and overlays. A missing field has no source position; do not draw an invented box.
- Normalize candidate text before matching: Unicode normalization, digit conversion, whitespace collapse and punctuation cleanup. Preserve the original displayed value.
- If the match is partial, ambiguous, multiple, or below configured confidence, return no box. The textual finding remains visible.

## Approved Client Report UI refinement (Dec 4)

Keep the original two-screen proposal and existing Saqr visual language. Do not redesign navigation, logo, palette, card styles or primary CTA. User approved the simplified original layout, not the later illustrative phone renderings.

- **Report to client:** existing back header (Batch results / Client report), title only (no explanatory subtitle); white recipient card with mint icon, client name, finance contact and actual available contact channel; dark teal Action required tile with prominent invoice and supplier counts; Supplier follow-ups section with white cards, supplier names, invoice counts, existing risk badges and concise issue rows; shared dark teal Preview report CTA with gold arrow. No standalone duplicate-exclusion annotation on this screen; preserve the relevant excluded-duplicate information in the verified report body. Counts/severity/eligibility must come from verified server facts, not client-side tax inference.
- **Message preview:** existing back header and EN/AR toggle, Ready to share title without subtitle; mint recipient/message panel and white chat preview card, emphasize the verified summary and supplier names; separate Forward-ready notes cards with supplier-specific text and individual copy icon. Keep only the green Open WhatsApp primary action in the normal configured-contact state; remove the always-visible report-level Copy report / Email row. If WhatsApp is missing, invalid or unavailable, expose appropriate Copy report and email fallback (email only if configured). Preserve necessary safety, missing-contact, validation and recovery messages; do not suppress them as decorative annotations.
- Keep the full verified report and each supplier note reviewable; no invented contacts, direct supplier delivery or automatic send. Actual report-body composition (including whether notes are embedded) and live DTO agreement remain open. All illustrative names/counts are synthetic. No change to report eligibility, language parity, or OPENED/COPIED event semantics.

## Report actions and presentation

- Show the selected client's finance contact clearly before opening an external app.
- Use the selected client's `contact_whatsapp` field defined in [`06-data-model-and-api.md`](06-data-model-and-api.md#entities). Prefill only the verified `ClientReport.body`, once. Its server-side composition remains open in [08](08-delivery-and-open-decisions.md#open-decisions--do-not-silently-guess); always keep supplier notes separately visible and copyable.
- Email uses `Client.contact_email` and opens a `mailto:` draft.
- Copy remains available when there is no valid contact, the external app is unavailable, or the user prefers not to open it.
- Display supplier notes separately with clear supplier/invoice context and a copy/forward affordance. The client decides whether to forward each note.
- Never claim that opening a link means a report was delivered or sent.

## Visual system and copy

- Visual language, component recipes and per-screen layouts: [25](25-visual-language.md). Token values: [16](16-design-tokens.md). Grid and shell: [24](24-ui-layout-standards.md). Do not restate colour values here.
- Summary: sand ground, deep-teal ink, soft-teal character blob, gold highlights, flat white cards, Plus Jakarta Sans; one character moment and one primary action per screen.
- Risk colours: red HIGH, amber MEDIUM, green CLEAR, neutral grey for needs review, always paired with an explicit label.
- WhatsApp actions use WhatsApp green.
- Saqr lines: plain language, under 20 words, explain the problem and the next action.
- Keep invoice detail focused on findings and evidence; no repeated generic disclaimer or explanatory checks card on this screen. Preserve review-state warnings and appropriate review language in reports and product-level disclosures.

## Accessibility requirements

- Never convey risk by colour alone; include text labels.
- Label camera and upload controls; provide a visible camera-denied explanation and a keyboard-accessible upload alternative.
- Saqr's spoken text remains visible and readable.
- Make Arabic/English language selection explicit; preserve RTL behaviour for Arabic screens, reports and supplier notes.
- Announce batch progress and status changes accessibly; do not rely only on animated scan lines or colour.

## Data ownership reminders

- UI does not calculate or override VAT amounts, risk totals, rule outcomes or numeric claims.
- UI only renders confirmed OCR boxes returned by the API.
- UI only displays checked Saqr/report text; it must not render rejected raw model output.
- The client finance contact is the recipient of the report; supplier notes are not supplier-addressed automated messages.

### Dec 2 frontend proposal

The product update explores separating the base risk mood from transient animation and speech. This remains a proposal; the approved `SaqrMood` contract above remains in force until the team confirms a change. Camera preference and fallback behaviour are described in [Camera and upload behaviour](#camera-and-upload-behaviour).

Phase 6: `/invoices/[invoiceId]` renders private canonical raster pages, zero-based pagination, exact normalized boxes only on dimension-matched READY pages, finding location, evidence and verified Saqr line. Missing/ambiguous fields remain textual; manual review has read-only unverified candidate fields, no clearance. Synthetic demo has a two-page arithmetic example; mock uploaded photos can show prepared raster bytes, actual PDF rendering requires I.03. See [Phase 6 task](plans/tasks/6.01-6.05-invoice-detail.md).

Phase 7 runtime uses deterministic moods and only nonblank verified READY explanations. SVG poses remain provisional; final clay assets and voice remain open. See [task plan](plans/tasks/7.02-7.05-saqr-character.md).
