import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// https://vite.dev/config/
export default defineConfig({
	plugins: [react()],
	server: {
		// For local development, run the backend with `npm run dev` in ../backend.
		proxy: { "/api": "http://localhost:3000" },
	},
});
