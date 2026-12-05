export type SseEvent = { event: string; data: unknown };

/**
 * Split a text buffer into the complete Server-Sent Events it holds and the unfinished rest.
 * Call it again with `rest` plus the next chunk. Events whose data is not valid JSON are skipped.
 */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const parts = buffer.replace(/\r\n/g, "\n").split("\n\n");
  const rest = parts.pop() ?? "";
  const events: SseEvent[] = [];

  for (const part of parts) {
    let event = "message";
    const data: string[] = [];
    for (const line of part.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
    }
    if (data.length === 0) continue;
    try {
      events.push({ event, data: JSON.parse(data.join("\n")) });
    } catch {
      // a malformed event must not stop the stream
    }
  }
  return { events, rest };
}
