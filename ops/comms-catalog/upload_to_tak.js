#!/usr/bin/env node
/**
 * Run inside tak-portal:
 *   node /tmp/comms-catalog-upload/upload_to_tak.js
 * Points every ATAK device at the house Comms catalog on the next enroll or connect.
 */
const fs = require("fs");
const path = require("path");
const tak = require("/usr/src/app/services/tak.service");

const PREF =
  process.env.COMMS_CATALOG_PREF ||
  "/tmp/comms-catalog-upload/comms-catalog.pref";
const PROFILE_ENROLL = "GPTAK-Comms-Catalog";
const PROFILE_CONNECT = "GPTAK-Comms-Catalog-OnConnect";
const GROUPS = ["APRS", "CERT", "Common", "Community", "E2E", "GIS", "GMRS", "HAM"];

async function putProfileFile(client, profile, buf, filename) {
  const r = await client.put(
    `/api/device/profile/${encodeURIComponent(profile)}/file`,
    buf,
    {
      params: { filename },
      headers: { "Content-Type": "application/octet-stream" },
      maxBodyLength: Infinity,
      maxContentLength: Infinity,
      validateStatus: () => true,
    }
  );
  console.log("profile file", profile, filename, r.status, JSON.stringify(r.data).slice(0, 300));
  if (r.status < 200 || r.status >= 300) {
    throw new Error("profile file upload failed " + r.status);
  }
  return r;
}

async function upsertProfile(client, name, { applyOnConnect }) {
  const qs = GROUPS.map((g) => "group=" + encodeURIComponent(g)).join("&");
  const create = await client.post(`/api/device/profile/${encodeURIComponent(name)}?${qs}`, null, {
    validateStatus: () => true,
  });
  console.log("profile create", name, create.status, JSON.stringify(create.data).slice(0, 300));

  const current = await client.get(`/api/device/profile/${encodeURIComponent(name)}`, {
    validateStatus: () => true,
  });
  const id = current.data && current.data.data && current.data.data.id;
  if (!id) {
    throw new Error("profile id missing for " + name + " " + JSON.stringify(current.data).slice(0, 400));
  }
  const type = applyOnConnect ? "Connection" : "Enrollment";
  const update = await client.put(
    `/api/device/profile/${encodeURIComponent(name)}`,
    {
      id,
      name,
      active: true,
      type,
      groups: ["APPLY_TO_ALL_GROUPS"],
    },
    { headers: { "Content-Type": "application/json" }, validateStatus: () => true }
  );
  console.log(
    "profile update",
    name,
    update.status,
    "id",
    id,
    type,
    JSON.stringify(update.data).slice(0, 240)
  );
  if (update.status < 200 || update.status >= 300) {
    throw new Error("profile update failed " + update.status);
  }
}

async function main() {
  const client = tak.buildTakAxios({ timeout: 120000, allowInsecureServer: true });
  const prefBuf = fs.readFileSync(PREF);
  console.log("pref", PREF, prefBuf.length);

  for (const [name, flags] of [
    [PROFILE_ENROLL, { applyOnConnect: false }],
    [PROFILE_CONNECT, { applyOnConnect: true }],
  ]) {
    await upsertProfile(client, name, flags);
    await putProfileFile(client, name, prefBuf, path.basename(PREF));
    const files = await client.get(`/api/device/profile/${encodeURIComponent(name)}/files`, {
      validateStatus: () => true,
    });
    console.log("profile files", name, JSON.stringify(files.data).slice(0, 800));
  }

  const list = await client.get("/api/device/profile", { validateStatus: () => true });
  const rows = (list.data && list.data.data) || [];
  for (const row of rows) {
    if (String(row.name || "").includes("Comms")) {
      console.log("saved", row.id, row.name, "enroll", row.applyOnEnrollment, "connect", row.applyOnConnect, "active", row.active);
    }
  }
  console.log("DONE");
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
