export const config = {
  databaseUrl: process.env.DATABASE_URL ?? "memory://local",
  taxRate: Number(process.env.TAX_RATE ?? "0.2"),
};
