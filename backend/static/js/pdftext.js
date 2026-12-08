/* PDF → 文本。只在用户选了 PDF 时动态 import，避免给普通页面加 ~1.7MB。
   抽取在浏览器里做：Worker 是 pyodide，纯 Python 解析 PDF 容易撞 CPU 限制。 */

let libPromise = null;

const load = () => {
  libPromise ??= import("/vendor/pdfjs/pdf.min.mjs").then((lib) => {
    lib.GlobalWorkerOptions.workerSrc = "/vendor/pdfjs/pdf.worker.min.mjs";
    return lib;
  });
  return libPromise;
};

export async function extractPdfText(file) {
  const pdfjs = await load();
  const data = new Uint8Array(await file.arrayBuffer());
  const doc = await pdfjs.getDocument({ data, isEvalSupported: false }).promise;
  const pages = [];
  for (let i = 1; i <= doc.numPages; i++) {
    const page = await doc.getPage(i);
    const content = await page.getTextContent();
    let text = "";
    for (const item of content.items) {
      text += (item.str || "") + (item.hasEOL ? "\n" : " ");
    }
    text = text.replace(/[ \t]+\n/g, "\n").replace(/\n{3,}/g, "\n\n").trim();
    if (text) pages.push(text);
  }
  await doc.destroy();
  return pages.join("\n\n");
}
