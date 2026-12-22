import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/browser",
  use: {
    baseURL: "http://127.0.0.1:47817",
    channel: process.env.PW_CHANNEL || undefined,
  },
  webServer: {
    command: "python3 -m http.server 47817 --bind 127.0.0.1 --directory admin",
    url: "http://127.0.0.1:47817",
    stderr: "ignore",
  },
});
