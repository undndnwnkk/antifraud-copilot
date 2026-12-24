import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

import { securityHeaders } from "./src/securityHeaders";
import { readSettings } from "./src/settings";

const ENV_DIR = "..";

function nginxHeaders(mode: string): Plugin {
  return {
    name: "nginx-security-headers",
    apply: "build",
    generateBundle() {
      const source = securityHeaders(readSettings(loadEnv(mode, ENV_DIR, "VITE_")));
      this.emitFile({ type: "asset", fileName: "security-headers.inc", source });
    },
  };
}

export default defineConfig(({ mode }) => ({
  plugins: [react(), nginxHeaders(mode)],
  envDir: ENV_DIR,
  server: { port: 5173, strictPort: true },
  preview: { port: 5173, strictPort: true },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    restoreMocks: true,
  },
}));
