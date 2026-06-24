import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendDir = path.resolve(__dirname, '..');
const repoRoot = path.resolve(frontendDir, '..');

const MAX_WASM_GZIP_BYTES = 120 * 1024;

const wasmSrcDir = path.join(repoRoot, 'twin-core', 'pkg');
const wasmDestDir = path.join(frontendDir, 'public', 'wasm');
const wasmFiles = ['twin_core_bg.wasm', 'twin_core.js'];

const headAudioSrcDir = path.join(
  frontendDir,
  'node_modules',
  '@met4citizen',
  'headaudio',
  'dist'
);
const headAudioDestDir = path.join(frontendDir, 'public', 'headaudio');
const headAudioFiles = [
  'headaudio.min.mjs',
  'headworklet.min.mjs',
  'model-en-mixed.bin',
];

function copyFileChecked(src, dest, hint) {
  if (!fs.existsSync(src)) {
    throw new Error(`Missing required asset: ${src}\n${hint}`);
  }
  fs.copyFileSync(src, dest);
}

function main() {
  fs.mkdirSync(wasmDestDir, { recursive: true });
  for (const file of wasmFiles) {
    copyFileChecked(
      path.join(wasmSrcDir, file),
      path.join(wasmDestDir, file),
      'Build twin-core first: cd twin-core && wasm-pack build --target web --release'
    );
  }

  const wasmPath = path.join(wasmDestDir, 'twin_core_bg.wasm');
  const wasmBytes = fs.readFileSync(wasmPath);
  const gzippedBytes = zlib.gzipSync(wasmBytes, { level: 9 }).byteLength;
  const rawKb = (wasmBytes.byteLength / 1024).toFixed(1);
  const gzKb = (gzippedBytes / 1024).toFixed(1);

  if (gzippedBytes > MAX_WASM_GZIP_BYTES) {
    throw new Error(
      `twin_core_bg.wasm exceeds 120 KiB gzipped budget: ${gzippedBytes} bytes (${gzKb} KiB gz > 120.0 KiB)`
    );
  }

  fs.mkdirSync(headAudioDestDir, { recursive: true });
  for (const file of headAudioFiles) {
    copyFileChecked(
      path.join(headAudioSrcDir, file),
      path.join(headAudioDestDir, file),
      'Install frontend dependencies first: cd frontend && npm install'
    );
  }

  console.log(
    `Copied twin-core WASM (${wasmBytes.byteLength} B raw / ${rawKb} KiB, ${gzippedBytes} B gz / ${gzKb} KiB) -> public/wasm/`
  );
  console.log(`Copied @met4citizen/headaudio assets -> public/headaudio/`);
}

main();
