// Docs: https://www.instantdb.com/docs/permissions
//
// Empty on purpose: every client uses the shared admin token (the Python SDK is
// admin-only), which bypasses permissions entirely. There is no per-user auth to
// gate, so no rules are needed. See HANDOFF.md ("Trusted clients").

import type { InstantRules } from "@instantdb/core";

const rules = {} satisfies InstantRules;

export default rules;
