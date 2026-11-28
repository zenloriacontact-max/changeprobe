import { createApp } from "./http.ts";
import { getProfile } from "./users/service.ts";
import { listInvoices } from "./billing/invoice.ts";

export const app = createApp();
app.get("/api/users/:id", (p) => getProfile(p.id));
app.get("/api/invoices", () => listInvoices());
