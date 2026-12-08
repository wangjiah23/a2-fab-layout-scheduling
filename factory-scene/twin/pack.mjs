import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import { build } from 'esbuild';

const [first, second, ...cases] = process.argv.slice(2);
const workbench = first === '--workbench';
if (!first || (workbench && (!second || !cases.length))) {
  console.error('Usage: node pack.mjs <case directory> [output HTML name]');
  console.error('       node pack.mjs --workbench <output directory> <case directory>...');
  process.exit(1);
}
const here = fileURLToPath(new URL('.', import.meta.url));
const output = resolve(workbench ? second : first);
const read = file => readFile(join(here, file), 'utf8');
const [page, css, license, bundle] = await Promise.all([
  read('viewer.html'), read('viewer.css'), read('node_modules/three/LICENSE'),
  build({ absWorkingDir: here, entryPoints: ['viewer.js'], bundle: true, write: false,
    format: 'iife', target: 'es2022', minify: true, legalComments: 'inline' }),
]);
const encode = buffer => gzipSync(buffer, { level: 9 }).toString('base64');
const template = page.replace('__CSS__', () => css).replace('__LICENSE__', () => license)
  .replace('__JS__', () => bundle.outputFiles[0].text.replace(/<\/script/gi, '<\\/script'));
const inputs = await Promise.all((workbench ? cases : [first]).map(async (directory, index) => {
  const path = resolve(directory);
  const data = JSON.parse(await readFile(join(path, 'twin.json'), 'utf8'));
  const filename = workbench ? (index ? `case-${index + 1}.html` : 'A2-布局与搬运工作台.html') : second ?? '数字孪生.html';
  return { path, data, filename };
}));
const choices = inputs.map(({ data, filename }) => ({ label: data.layout_choice?.label ?? data.title, filename }));
await mkdir(output, { recursive: true });
for (const { path, data, filename } of inputs) {
  const model = await readFile(join(path, 'factory.glb'));
  const renders = Object.fromEntries(await Promise.all(Object.entries(data.renders ?? {}).map(async ([view, file]) =>
    [view, 'data:image/png;base64,' + (await readFile(join(path, file))).toString('base64')])));
  const metadata = { ...data, renders, ...(workbench ? { choices, currentPage: filename } : {}) };
  const html = template.replace('__MODEL__', () => encode(model))
    .replace('__DATA__', () => encode(Buffer.from(JSON.stringify(metadata))));
  const destination = join(output, filename);
  await writeFile(destination, html);
  console.log(`${destination} (${Math.round(Buffer.byteLength(html) / 1024)} KB)`);
}
