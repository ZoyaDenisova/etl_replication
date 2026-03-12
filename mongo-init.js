const dbName = process.env.MONGO_DB || "replica";
const appUser = process.env.MONGO_APP_USERNAME;
const appPassword = process.env.MONGO_APP_PASSWORD;

if (!appUser || !appPassword) {
  throw new Error("MONGO_APP_USERNAME and MONGO_APP_PASSWORD must be set");
}

const appDb = db.getSiblingDB(dbName);

const existingUser = appDb.getUser(appUser);
if (!existingUser) {
  appDb.createUser({
    user: appUser,
    pwd: appPassword,
    roles: [{ role: "readWrite", db: dbName }],
  });
}

const collections = appDb.getCollectionNames();

if (!collections.includes("customers_replica")) {
  appDb.createCollection("customers_replica");
}

if (!collections.includes("sync_state")) {
  appDb.createCollection("sync_state");
}

appDb.customers_replica.createIndex(
  { email: 1 },
  { unique: true, name: "uq_email" }
);

appDb.customers_replica.createIndex(
  { synced_at: 1 },
  { name: "idx_synced_at" }
);

appDb.sync_state.createIndex(
  { _id: 1 },
  { unique: true, name: "uq_state_id" }
);