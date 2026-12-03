import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'path';

// StudioMate's text-style renderer (the Thumbnail Maker's looks) is imported, never copied (StudioMate rule 7):
// the wizard's thumbnail text wears exactly the styles saved there. One fabric for both trees.
const STUDIOMATE_LIB = resolve(__dirname, '../../StudioMate/client/src/lib');

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@sm': STUDIOMATE_LIB }, dedupe: ['fabric'] },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        index: resolve(__dirname, 'index.html'),
        output: resolve(__dirname, 'output.html'),
        video: resolve(__dirname, 'video.html'),
        sfx: resolve(__dirname, 'sfx.html'),
        videos: resolve(__dirname, 'videos.html'),
        prompter: resolve(__dirname, 'prompter.html'),
      },
    },
  },
  server: {
    port: 5280,
    fs: { allow: [resolve(__dirname, '..'), STUDIOMATE_LIB] },
    proxy: {
      '/api': 'http://127.0.0.1:8780',
      '/media': 'http://127.0.0.1:8780',
      '/ws': { target: 'ws://127.0.0.1:8780', ws: true },
    },
  },
});
