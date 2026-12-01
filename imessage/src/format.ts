// Turning OpenPoke's replies into iMessage bubbles.

export const MAX_CHARS = 1800; // one bubble that still reads comfortably; longer replies are split

// iMessage shows markdown literally, so replies are turned into plain text at the edge.
export function plain(text: string): string {
  return text
    .replace(/```[a-z]*\n?([\s\S]*?)```/g, "$1") // code fences: keep the code
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\((\S+?)\)/g, "$1 ($2)") // [text](url) -> text (url)
    .replace(/\*\*(.+?)\*\*|__(.+?)__/g, "$1$2")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/^(\s*)[-*]\s+/gm, "$1• ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// Split at paragraph, then line, then sentence boundaries, so no bubble is cut mid-word.
export function bubbles(text: string, max = MAX_CHARS): string[] {
  const out: string[] = [];
  let rest = text;
  while (rest.length > max) {
    const window = rest.slice(0, max);
    const cut = [window.lastIndexOf("\n\n"), window.lastIndexOf("\n"), window.lastIndexOf(". ")].find((i) => i > max / 2);
    const at = cut === undefined ? max : cut + 1;
    out.push(rest.slice(0, at).trim());
    rest = rest.slice(at).trim();
  }
  if (rest) out.push(rest);
  return out;
}
