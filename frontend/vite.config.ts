import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

const runtimeEnv = (
  globalThis as { process?: { env?: Record<string, string | undefined> } }
).process?.env;

export default defineConfig(({ mode }) => {
  const fileEnv = loadEnv(mode, ".", "");
  const apiTarget =
    runtimeEnv?.VITE_API_TARGET ||
    fileEnv.VITE_API_TARGET ||
    "http://127.0.0.1:8000";

  return {
    plugins: [react()],
    server: {
      host: "127.0.0.1",
      port: 5173,
      proxy: {
        "/v1": {
          target: apiTarget,
          changeOrigin: true,
        },
        "/health": {
          target: apiTarget,
          changeOrigin: true,
        },
      },
    },
  };
});
