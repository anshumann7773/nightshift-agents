/** Models write a little Markdown. This shows its bold words, code and headings, and nothing else. */
export function Rich({ text }: { text: string }) {
  return <>{text.replace(/^#+ (.*)$/gm, "**$1**").split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part, index) =>
    part.startsWith("**") && part.length > 4 ? <b key={index}>{part.slice(2, -2)}</b>
      : part.startsWith("`") && part.length > 2 ? <code key={index}>{part.slice(1, -1)}</code> : part)}</>;
}
