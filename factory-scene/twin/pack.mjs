import { readFile, writeFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import { build } from 'esbuild';

const [directory, filename = '数字孪生.html'] = process.argv.slice(2);
if (!directory) {
  console.error('Usage: node pack.mjs <directory with factory.glb and twin.json> [output HTML name]');
  process.exit(1);
}
const here = fileURLToPath(new URL('.', import.meta.url));
const output = resolve(directory);
const read = file => readFile(join(here, file), 'utf8');
const [model, data, page, css, license, bundle] = await Promise.all([
  readFile(join(output, 'factory.glb')), readFile(join(output, 'twin.json')),
  read('viewer.html'), read('viewer.css'), read('node_modules/three/LICENSE'),
  build({ absWorkingDir: here, entryPoints: ['viewer.js'], bundle: true, write: false,
    format: 'iife', target: 'es2022', minify: true, legalComments: 'inline' }),
]);
const encode = buffer => gzipSync(buffer, { level: 9 }).toString('base64');
const html = page.replace('__CSS__', () => css).replace('__LICENSE__', () => license)
  .replace('__MODEL__', () => encode(model)).replace('__DATA__', () => encode(data))
  .replace('__JS__', () => bundle.outputFiles[0].text.replace(/<\/script/gi, '<\\/script'));
const path = join(output, filename);
await writeFile(path, html);
console.log(`${path} (${Math.round(Buffer.byteLength(html) / 1024)} KB)`);
