"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");

const modulePath = process.argv[2];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const { persistCanonicalStudentIdentity } = require(modulePath);
const rows = [];

assert.match(input.productAccountId, /^[0-9a-f-]{36}$/i);
assert.equal(input.issuer, "https://conecta-hml.vivaion.com.br/identity");
assert.equal(typeof input.subject, "string");
assert.ok(input.subject.length > 0 && input.subject.length <= 500);

const db = {
  async query(sql, args) {
    assert.doesNotMatch(sql, /\bcpf\b|\bemail\b/i);
    if (sql.includes("INSERT INTO vivaion_student_identity_links")) {
      const [tenantId, studentUserId, issuer, subject] = args;
      const conflict = rows.some((row) => row.tenantId === tenantId && (
        row.studentUserId === studentUserId || (row.issuer === issuer && row.subject === subject)
      ));
      if (conflict) return { rowCount: 0, rows: [] };
      rows.push({ tenantId, studentUserId, issuer, subject });
      return { rowCount: 1, rows: [{ tenant_id: tenantId }] };
    }
    if (sql.includes("SELECT student_user_id::text AS student_user_id")) {
      const [tenantId, studentUserId, issuer, subject] = args;
      const matches = rows.filter((row) => row.tenantId === tenantId && (
        row.studentUserId === studentUserId || (row.issuer === issuer && row.subject === subject)
      )).slice(0, 2);
      return {
        rowCount: matches.length,
        rows: matches.map((row) => ({
          student_user_id: row.studentUserId,
          issuer: row.issuer,
          subject: row.subject,
        })),
      };
    }
    throw new Error("Unexpected Student identity query");
  },
};

(async () => {
  const args = {
    tenantId: input.tenantId,
    studentUserId: input.studentUserId,
    issuer: input.issuer,
    subject: input.subject,
  };
  const firstPersisted = await persistCanonicalStudentIdentity(db, args);
  const sameLinkReplay = await persistCanonicalStudentIdentity(db, args);
  const differentSubjectForSameStudentRejected = !(await persistCanonicalStudentIdentity(db, {
    ...args, subject: `${args.subject}-different`,
  }));
  const sameSubjectForDifferentStudentRejected = !(await persistCanonicalStudentIdentity(db, {
    ...args, studentUserId: "44444444-4444-4444-8444-444444444444",
  }));

  assert.equal(rows.length, 1);
  assert.deepEqual(rows[0], {
    tenantId: args.tenantId,
    studentUserId: args.studentUserId,
    issuer: args.issuer,
    subject: args.subject,
  });
  process.stdout.write(JSON.stringify({
    firstPersisted,
    sameLinkReplay,
    differentSubjectForSameStudentRejected,
    sameSubjectForDifferentStudentRejected,
    linkRows: rows.length,
    productAccountPresent: true,
  }));
})().catch((error) => {
  process.stderr.write(`${error?.name ?? "Error"}: Student contract bridge failed\n`);
  process.exitCode = 1;
});
