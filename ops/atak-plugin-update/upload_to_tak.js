#!/usr/bin/env node
/**
 * Run inside tak-portal:
 *   node /tmp/plugin-update-upload/upload_to_tak.js
 * Uses TAK Portal's existing mTLS client against TAK Server.
 */
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { Blob } = require("node:buffer");
const tak = require("/usr/src/app/services/tak.service");
const dataPackagesSvc = require("/usr/src/app/services/dataPackages.service");

const ZIP =
  process.env.PLUGIN_UPDATE_ZIP ||
  "/tmp/plugin-update-upload/GPTAK_Plugin_Update_Server.zip";
const PREF =
  process.env.PLUGIN_UPDATE_PREF ||
  "/tmp/plugin-update-upload/plugin-update.pref";
const PROFILE_ENROLL = "GPTAK-Plugin-Update";
const PROFILE_CONNECT = "GPTAK-Plugin-Update-OnConnect";
const GROUPS = ["APRS", "CERT", "Common", "Community", "E2E", "GIS", "GMRS", "HAM"];

function hashFile(p) {
  return crypto.createHash("sha256").update(fs.readFileSync(p)).digest("hex");
}

async function putProfileFile(client, profile, buf, filename, contentType) {
  const r = await client.put(
    `/api/device/profile/${encodeURIComponent(profile)}/file`,
    buf,
    {
      params: { filename },
      headers: { "Content-Type": contentType },
      maxBodyLength: Infinity,
      maxContentLength: Infinity,
      validateStatus: () => true,
    }
  );
  console.log("profile file", profile, filename, r.status);
  return r;
}

async function upsertProfile(client, name, { applyOnEnrollment, applyOnConnect }) {
  const qs = GROUPS.map((g) => "group=" + encodeURIComponent(g)).join("&");
  const create = await client.post(`/api/device/profile/${encodeURIComponent(name)}?${qs}`, null, {
    validateStatus: () => true,
  });
  console.log("profile create", name, create.status, JSON.stringify(create.data).slice(0, 300));

  const current = await client.get(`/api/device/profile/${encodeURIComponent(name)}`, {
    validateStatus: () => true,
  });
  const id = current.data && current.data.data && current.data.data.id;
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
    JSON.stringify(update.data).slice(0, 200)
  );
}

async function main() {
  const client = tak.buildTakAxios({ timeout: 120000, allowInsecureServer: true });
  const zipBuf = fs.readFileSync(ZIP);
  const prefBuf = fs.readFileSync(PREF);
  const zipHash = hashFile(ZIP);
  const filename = path.basename(ZIP);
  console.log("zip", ZIP, zipBuf.length, zipHash);
  console.log("groups", GROUPS.join(","));

  try {
    const out = await dataPackagesSvc.uploadDataPackage(zipBuf, filename, {
      mimeType: "application/zip",
      keywords: "missionpackage,plugin,update,atak",
      tool: "public",
      creator_uid: "tak-portal",
    });
    console.log("missionupload", JSON.stringify(out).slice(0, 600));
  } catch (e) {
    console.log("dataPackagesSvc.upload failed, falling back to Marti", e.message);
    const form = new FormData();
    form.append("assetfile", new Blob([zipBuf], { type: "application/zip" }), filename);
    const r = await client.post("/sync/missionupload", form, {
      params: { hash: zipHash, filename, creatorUid: "tak-portal" },
      maxBodyLength: Infinity,
      maxContentLength: Infinity,
      validateStatus: () => true,
    });
    console.log(
      "missionupload",
      r.status,
      typeof r.data === "string" ? r.data.slice(0, 400) : JSON.stringify(r.data).slice(0, 400)
    );
  }

  try {
    const tool = await client.put(`/api/sync/metadata/${zipHash}/tool`, "public", {
      headers: { "Content-Type": "text/plain; charset=utf-8" },
      validateStatus: () => true,
    });
    console.log("tool", tool.status);
    const kw = await client.put(
      `/api/sync/metadata/${zipHash}/keywords`,
      ["missionpackage", "plugin", "update", "atak"],
      { headers: { "Content-Type": "application/json" }, validateStatus: () => true }
    );
    console.log("keywords", kw.status);
  } catch (e) {
    console.log("metadata warn", e.message);
  }

  for (const [name, flags] of [
    [PROFILE_ENROLL, { applyOnEnrollment: true, applyOnConnect: false }],
    [PROFILE_CONNECT, { applyOnEnrollment: false, applyOnConnect: true }],
  ]) {
    await upsertProfile(client, name, flags);
    await putProfileFile(client, name, prefBuf, path.basename(PREF), "application/octet-stream");
    await putProfileFile(client, name, zipBuf, filename, "application/zip");

    const files = await client.get(`/api/device/profile/${encodeURIComponent(name)}/files`, {
      validateStatus: () => true,
    });
    console.log("profile files", name, JSON.stringify(files.data).slice(0, 700));
  }

  const list = await client.get("/api/device/profile", { validateStatus: () => true });
  console.log("profiles", JSON.stringify(list.data).slice(0, 2000));
  console.log("DONE", { zipHash, filename, groups: GROUPS });
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
