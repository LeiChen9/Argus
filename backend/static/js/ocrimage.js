/* 多张 JD 截图 → 文本。tesseract.js 全自托管在 /vendor/ocr（中文模型），
   纯浏览器 Web Worker 里跑，不吃 Worker 的 CPU。只在选了图片时动态 import，
   不给普通页面加十几 MB。

   oem=1（仅 LSTM）：所以浏览器只会按设备能力挑 3 个 core 之一
   （relaxedsimd-lstm / simd-lstm / lstm），三个都已 vendored。 */

const V = `${location.origin}/vendor/ocr`;
let workerPromise = null;

const getWorker = () => {
  workerPromise ??= import(`${V}/tesseract.esm.min.js`).then(({ default: Tesseract }) =>
    Tesseract.createWorker("chi_sim", 1, {
      workerPath: `${V}/worker.min.js`,
      corePath: V,
      langPath: V,
      gzip: true,
    }));
  return workerPromise;
};

/** 按传入顺序逐张识别，返回与 files 一一对应的文本数组。 */
export async function imagesToText(files, onProgress) {
  const worker = await getWorker();
  const out = [];
  for (let i = 0; i < files.length; i++) {
    onProgress?.(i, files.length);
    const { data } = await worker.recognize(files[i]);
    out.push((data.text || "").trim());
  }
  onProgress?.(files.length, files.length);
  return out;
}
