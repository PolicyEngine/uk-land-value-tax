// Consume decoded chunks so the results file need not also live in memory
// as one long string. A quote, a doubled quote or CRLF can span chunks.
export async function readCsv(chunks, onRow) {
  let atStart = true;
  let fields = [];
  let field = "";
  let quoted = false;
  let afterQuote = false;
  let afterCR = false;

  function endRecord() {
    fields.push(field);
    onRow(fields);
    fields = [];
    field = "";
    afterQuote = false;
  }

  for await (const chunk of chunks) {
    if (!chunk.length) continue;
    const text = atStart && chunk.startsWith("\uFEFF") ? chunk.slice(1) : chunk;
    atStart = false;
    for (const char of text) {
      if (afterCR) {
        afterCR = false;
        if (char === "\n") continue;
      }
      if (quoted) {
        if (char === '"') {
          quoted = false;
          afterQuote = true;
        } else {
          field += char;
        }
      } else if (char === '"') {
        if (afterQuote) field += '"';
        else if (field) throw new Error("Unexpected quote in CSV field");
        quoted = true;
        afterQuote = false;
      } else if (char === ",") {
        fields.push(field);
        field = "";
        afterQuote = false;
      } else if (char === "\r" || char === "\n") {
        endRecord();
        afterCR = char === "\r";
      } else {
        if (afterQuote) throw new Error("Unexpected text after CSV quote");
        field += char;
      }
    }
  }
  if (quoted) throw new Error("Unclosed CSV quote");
  if (fields.length || field || afterQuote) endRecord();
}
