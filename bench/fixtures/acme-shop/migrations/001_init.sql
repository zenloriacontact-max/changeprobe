CREATE TABLE users (id TEXT PRIMARY KEY, first TEXT, last TEXT);
CREATE TABLE invoices (id TEXT PRIMARY KEY, user_id TEXT, cents INTEGER);
