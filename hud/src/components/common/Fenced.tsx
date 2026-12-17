/**
 * The untrusted-content fence, rendered.
 *
 * A tool result or a web page is still untrusted content in the HUD. It
 * stays fenced exactly as it is in the CLI: the markers are not stripped,
 * and the fenced region is not rendered as CASPER's own speech.
 */

const UNTRUSTED_START = "--- BEGIN UNTRUSTED TOOL OUTPUT ---";
const UNTRUSTED_END = "--- END UNTRUSTED TOOL OUTPUT ---";

interface FencedProps {
  content: string;
}

/**
 * Render a body, splitting it into its fenced and unfenced parts.
 *
 * The fenced part gets its own block, labelled as tool output. The
 * unfenced part is CASPER's own words.
 */
export function Fenced({ content }: FencedProps) {
  const start = content.indexOf(UNTRUSTED_START);
  if (start === -1) {
    return <span className="whitespace-pre-wrap">{content}</span>;
  }

  const end = content.indexOf(UNTRUSTED_END, start);
  const before = content.slice(0, start);
  // The markers stay in the rendered body. The HUD does not strip them: the
  // fence is the boundary the model reads, and the owner sees the same one.
  const body =
    end === -1
      ? content.slice(start)
      : content.slice(start, end + UNTRUSTED_END.length);
  const after = end === -1 ? "" : content.slice(end + UNTRUSTED_END.length);

  return (
    <>
      {before && <span className="whitespace-pre-wrap">{before}</span>}
      <span
        data-testid="untrusted"
        className="my-2 block rounded border border-amber-500/40 bg-amber-500/10 p-2 font-mono text-xs text-amber-200"
      >
        <span className="block font-sans font-semibold uppercase text-amber-400">
          tool output — untrusted content
        </span>
        <span className="whitespace-pre-wrap">{body}</span>
      </span>
      {after && <span className="whitespace-pre-wrap">{after}</span>}
    </>
  );
}
