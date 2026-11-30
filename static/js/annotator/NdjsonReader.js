/** Async-iterate JSON objects from a streaming newline-delimited-JSON fetch Response. */
export async function* readNdjson(response) {
  const reader = response.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    buf += dec.decode(value ?? new Uint8Array(), { stream: !done });
    let i;
    while ((i = buf.indexOf("\n")) >= 0) { const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (line) yield JSON.parse(line); }
    if (done) { if (buf.trim()) yield JSON.parse(buf); return; }
  }
}
