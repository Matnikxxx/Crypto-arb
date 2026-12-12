"use strict";
/* ---------- config validation (mirror of core/config.py) ---------- */
function flatten(obj, schema, prefix = "") {
  const leaf = new Set(Object.entries(schema.rules).filter(([, r]) => r.type === "dict").map(([k]) => k));
  const out = {};
  for (const [k, v] of Object.entries(obj || {})) {
    if (k.startsWith("_")) continue;
    const key = prefix + k;
    if (v && typeof v === "object" && !Array.isArray(v) && !leaf.has(key)) Object.assign(out, flatten(v, schema, key + "."));
    else out[key] = v;
  }
  return out;
}
function typeOk(t, v) {
  const num = (x) => typeof x === "number" && isFinite(x);
  return { number: num(v), int: Number.isInteger(v), bool: typeof v === "boolean", str: typeof v === "string", dict: v && typeof v === "object" && !Array.isArray(v),
    "list[str]": Array.isArray(v) && v.every((x) => typeof x === "string"), "list[number]": Array.isArray(v) && v.every(num) }[t] || false;
}
function validate(cfg, schema) {
  const flat = flatten(cfg, schema), errs = [];
  for (const k of Object.keys(flat)) if (!(k in schema.rules)) errs.push(`${k}: unknown key`);
  for (const [k, r] of Object.entries(schema.rules)) {
    if (!(k in flat)) { errs.push(`${k}: missing`); continue; }
    const v = flat[k];
    if (!typeOk(r.type, v)) { errs.push(`${k}: expected ${r.type}`); continue; }
    const vals = Array.isArray(v) ? v : [v];
    if (r.enum && vals.some((x) => !r.enum.includes(x))) errs.push(`${k}: value not in ${r.enum.join(", ")}`);
    if (r.min != null && vals.some((x) => typeof x === "number" && x < r.min)) errs.push(`${k}: below minimum ${r.min}`);
    if (r.max != null && vals.some((x) => typeof x === "number" && x > r.max)) errs.push(`${k}: above maximum ${r.max}`);
    if (r.min_items != null && v.length < r.min_items) errs.push(`${k}: needs at least ${r.min_items} item(s)`);
  }
  if (!errs.length) for (const [expr, msg] of schema.cross || []) {
    const m = expr.match(/^(.*) (<=|>=|<|>) (.*)$/);
    const val = (side) => side.split("+").reduce((a, t) => a + (t.trim() in flat ? Number(flat[t.trim()]) : Number(t)), 0);
    const [l, op, r] = [val(m[1]), m[2], val(m[3])];
    if (!({ "<": l < r, ">": l > r, "<=": l <= r, ">=": l >= r }[op])) errs.push(`${msg} (${expr})`);
  }
  return errs;
}
function diffFlat(a, b) { return Object.keys(b).filter((k) => JSON.stringify(a[k]) !== JSON.stringify(b[k])).map((k) => [k, b[k]]); }

if (typeof module !== "undefined") module.exports = { validate, flatten, diffFlat };
