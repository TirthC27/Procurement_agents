import { useEffect, useMemo, useRef, useState } from 'react';
import { FileSpreadsheet, Sigma, Table2 } from 'lucide-react';
import { accessHeaders, backend } from '../../../services/http';
import { Badge, cx, Modal, Notice, Segmented, Spinner } from '../../ui';

/** Read-only workbook preview produced by the backend (spreadsheet.preview). Cell text is untrusted supplier data. */
export interface SheetPreview {
  name: string;
  format: 'xlsx' | 'xls' | 'csv';
  sheet_count: number;
  sheets: {
    name: string; rows: string[][]; max_row: number; max_col: number; truncated: boolean; merged: string[]; hidden?: boolean;
    formulas: Record<string, { formula: string; status?: string }>;
    tables: { header_row: number; rows: number[]; columns: { ref: string; header: string; role: string; source: string }[] }[];
  }[];
  warnings: string[];
  formula_issues: { cell: string; formula: string; status: string; cached?: unknown; computed?: unknown; reason?: string }[];
  extraction?: { status: string; line_rows: { sheet: string; row: number; product: string; quantity: number | null; unit_price_inr: number | null; gst_pct: number | null }[]; note: string };
}

export interface CellEvidence { sheet: string; cell: string; ref: string; value: string; label?: string; formula?: string; formula_status?: string }

const letters = (index: number) => {
  let value = '';
  for (let n = index; n > 0; n = Math.floor((n - 1) / 26)) value = String.fromCharCode(65 + ((n - 1) % 26)) + value;
  return value;
};

const FORMULA_LABEL: Record<string, string> = {
  verified: 'Saved result matches the recalculated value', recalculated: 'Recalculated by BidTrust (no saved result)',
  stale: 'Saved result differs from its inputs', unverified: 'Not verified (unsupported formula)', cached_only: 'Saved result only; formula not re-verified',
};

export function SpreadsheetPreview({ preview, highlight = [], sheet: requested, maxHeight = 'max-h-[420px]' }: {
  preview: SheetPreview; highlight?: string[]; sheet?: string; maxHeight?: string;
}) {
  const [sheetName, setSheetName] = useState(requested || preview.sheets[0]?.name);
  useEffect(() => { if (requested) setSheetName(requested); }, [requested]);
  const sheet = preview.sheets.find(item => item.name === sheetName) || preview.sheets[0];
  const marked = useMemo(() => new Set(highlight.filter(ref => ref.startsWith(`${sheet?.name}!`)).map(ref => ref.split('!').pop())), [highlight, sheet?.name]);
  const headerRows = new Set(sheet?.tables.map(table => table.header_row));
  const target = useRef<HTMLTableCellElement>(null);
  useEffect(() => { target.current?.scrollIntoView({ block: 'center', inline: 'center' }); }, [sheetName, highlight.join(',')]);
  if (!sheet) return null;
  const width = Math.max(1, ...sheet.rows.map(row => row.length));
  let first = true;
  return (
    <div className="space-y-2" data-testid="spreadsheet-preview">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[13px]">
        <span className="inline-flex min-w-0 items-center gap-1.5 font-semibold text-ink"><FileSpreadsheet className="h-4 w-4 flex-shrink-0" />
          <span className="truncate">{preview.name}</span></span>
        <span className="text-xs text-muted">{preview.format.toUpperCase()} · {preview.sheet_count} worksheet{preview.sheet_count === 1 ? '' : 's'} · read-only</span>
      </div>
      {preview.sheets.length > 1 && <Segmented ariaLabel="Worksheet" value={sheet.name} onChange={setSheetName}
        items={preview.sheets.map(item => ({ id: item.name, label: item.name,
          badge: highlight.some(ref => ref.startsWith(`${item.name}!`)) ? <span className="h-1.5 w-1.5 rounded-full bg-line" aria-label="has cited cells" /> : undefined }))} />}
      <div className={cx('overflow-auto rounded-xl border border-hairline bg-surface', maxHeight)}>
        <table className="border-collapse text-xs">
          <thead className="sticky top-0 z-10 bg-subtle">
            <tr><th className="sticky left-0 z-20 w-9 border-b border-r border-hairline bg-subtle px-1.5 py-1" />
              {Array.from({ length: width }, (_, index) => <th key={index} className="min-w-[64px] border-b border-r border-hairline px-1.5 py-1 font-semibold text-muted">{letters(index + 1)}</th>)}</tr>
          </thead>
          <tbody>
            {sheet.rows.map((row, r) => (
              <tr key={r} className={headerRows.has(r + 1) ? 'bg-mint/50' : undefined}>
                <th className="sticky left-0 border-b border-r border-hairline bg-subtle px-1.5 py-1 text-right font-semibold text-muted bt-num">{r + 1}</th>
                {Array.from({ length: width }, (_, c) => {
                  const address = `${letters(c + 1)}${r + 1}`;
                  const hit = marked.has(address);
                  const formula = sheet.formulas[address];
                  const attach = hit && first;
                  if (attach) first = false;
                  return (
                    <td key={c} ref={attach ? target : undefined} data-cell={`${sheet.name}!${address}`}
                      title={formula ? `${formula.formula} · ${FORMULA_LABEL[formula.status || ''] || formula.status || ''}` : undefined}
                      className={cx('max-w-[220px] truncate border-b border-r border-hairline px-1.5 py-1 text-ink',
                        hit && 'bg-accent font-semibold outline outline-[1.5px] -outline-offset-1 outline-line',
                        formula?.status === 'stale' || formula?.status === 'unverified' ? 'text-butter-ink' : '')}>
                      {formula && <Sigma className="mr-0.5 inline h-3 w-3 text-muted" aria-label="formula" />}{row[c] || ''}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {sheet.truncated && <p className="text-xs text-muted">Showing the first {sheet.rows.length} rows and {width} columns of {sheet.max_row} × {sheet.max_col}.</p>}
      {preview.warnings.map(warning => <p key={warning} className="text-xs text-muted">{warning}</p>)}
    </div>
  );
}

/** Clickable cell references ("Quotation!F11"). Each opens the read-only preview with the cell highlighted. */
export function CellRefChips({ refs, preview }: { refs?: CellEvidence[]; preview?: SheetPreview }) {
  const [open, setOpen] = useState<CellEvidence | null>(null);
  if (!refs?.length) return <span className="text-muted">—</span>;
  return (
    <>
      <span className="flex flex-wrap gap-1">
        {refs.slice(0, 4).map(item => (
          <button key={item.ref} type="button" disabled={!preview} onClick={() => setOpen(item)} data-testid="cell-ref"
            title={`${item.value}${item.formula ? ` · ${item.formula}` : ''}`}
            className="rounded-md border border-hairline px-1.5 py-0.5 text-xs font-semibold text-ink hover:border-line disabled:cursor-default bt-num">
            {item.ref}
          </button>
        ))}
      </span>
      {preview && <Modal open={!!open} onClose={() => setOpen(null)} side width="max-w-3xl" title={`Spreadsheet evidence · ${open?.ref || ''}`}
        description={open ? `Value read: ${open.value}${open.formula ? ` · formula ${open.formula} (${FORMULA_LABEL[open.formula_status || ''] || open.formula_status})` : ''}` : undefined}>
        {open && <SpreadsheetPreview preview={preview} highlight={[open.ref]} sheet={open.sheet} maxHeight="max-h-[calc(100vh-220px)]" />}
      </Modal>}
    </>
  );
}

export const isSpreadsheet = (name?: string) => /\.(xlsx|xls|csv)$/i.test(name || '');
export const isMessage = (file?: { file_name?: string; kind?: string }) => file?.kind === 'message' || /\.txt$/i.test(file?.file_name || '');

/** Source panel for a spreadsheet or text-message submission (the PDF viewer is used for other files). */
export function AttachmentPreview({ details, apiRoot }: { details: any; apiRoot: string }) {
  const file = details?.attachments?.[details.attachments.length - 1];
  const evaluated: SheetPreview | undefined = details?.evaluation?.document?.format === 'spreadsheet' ? details.evaluation.document.spreadsheet : undefined;
  const [preview, setPreview] = useState<SheetPreview | null>(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    setPreview(null); setText(''); setError('');
    if (!file || evaluated) return;
    if (isMessage(file)) {
      fetch(`${apiRoot}${file.url}`, { headers: accessHeaders() }).then(response => { if (!response.ok) throw new Error(); return response.text(); }).then(setText).catch(() => setError('The message could not be loaded.'));
    } else if (isSpreadsheet(file.file_name)) {
      backend<SheetPreview>(`/submissions/${encodeURIComponent(details.bid_id)}/attachments/${encodeURIComponent(file.file_name)}/preview`)
        .then(setPreview).catch((failure: Error) => setError(failure.message));
    }
  }, [file?.url, !!evaluated]);
  const highlight = Object.values((details?.evaluation?.document?.cell_refs || {}) as Record<string, CellEvidence[]>).flat().map(item => item.ref);
  const status = details?.evaluation_state;
  return (
    <div className="flex h-full flex-col gap-2 overflow-auto p-4">
      <p className="text-xs text-muted" data-testid="extraction-status">Extraction status: {status === 'completed' ? 'evaluated' : status || 'not started'}
        {highlight.length > 0 && ` · ${highlight.length} cited cell${highlight.length === 1 ? '' : 's'} highlighted`}</p>
      {error && <Notice tone="error">{error}</Notice>}
      {isMessage(file) ? <pre className="whitespace-pre-wrap break-words rounded-xl bg-subtle p-3 text-[13px] leading-relaxed text-ink" data-testid="message-preview">
        {text || details?.evaluation?.document?.text || 'Loading…'}</pre>
        : (evaluated || preview) ? <SpreadsheetPreview preview={(evaluated || preview)!} highlight={highlight} maxHeight="max-h-[calc(100vh-220px)]" />
        : !error && <p className="flex items-center gap-2 text-xs text-muted"><Spinner className="h-3.5 w-3.5" /> Loading preview…</p>}
    </div>
  );
}

/** Validates a chosen spreadsheet with the backend (no inference, nothing stored) and shows what will be read. */
export function SpreadsheetFilePreview({ file }: { file: File }) {
  const [preview, setPreview] = useState<SheetPreview | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let stale = false;
    setPreview(null);
    setError('');
    const form = new FormData();
    form.append('file', file);
    backend<SheetPreview>('/demo-api/spreadsheet-preview', { method: 'POST', body: form })
      .then(value => { if (!stale) setPreview(value); })
      .catch((failure: Error) => { if (!stale) setError(failure.message); });
    return () => { stale = true; };
  }, [file]);
  if (error) return <Notice tone="error" data-testid="spreadsheet-error">{error}</Notice>;
  if (!preview) return <p className="flex items-center gap-2 text-xs text-muted"><Spinner className="h-3.5 w-3.5" /> Checking the spreadsheet…</p>;
  const rows = preview.extraction?.line_rows || [];
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-center gap-2 text-xs text-muted">
        <Badge tone={rows.length ? 'green' : 'yellow'} dot={false}><Table2 className="mr-1 inline h-3 w-3" />{rows.length ? `${rows.length} product row${rows.length === 1 ? '' : 's'} found` : 'No product table recognised yet'}</Badge>
        {rows.length > 0 && <span>Rows {rows.map(row => `${row.sheet}!${row.row}`).join(', ')}</span>}
      </p>
      <SpreadsheetPreview preview={preview} highlight={rows.map(row => `${row.sheet}!A${row.row}`)} maxHeight="max-h-[260px]" />
    </div>
  );
}
