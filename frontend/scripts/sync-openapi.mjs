#!/usr/bin/env node
/**
 * Sync strict TypeScript contract types from ../docs/openapi.json
 * into src/lib/openapi-types.ts.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendRoot = path.resolve(__dirname, "..");
const defaultSchemaPath = path.resolve(frontendRoot, "..", "docs", "openapi.json");
const outputPath = path.resolve(frontendRoot, "src", "lib", "openapi-types.ts");

const args = new Set(process.argv.slice(2));
const checkOnly = args.has("--check");

function refName(ref) {
  const parts = String(ref).split("/");
  return parts[parts.length - 1] || "unknown";
}

function schemaToTs(schema, indent = "  ") {
  if (!schema || typeof schema !== "object") {
    return "unknown";
  }
  if (schema.$ref) {
    return refName(schema.$ref);
  }
  if (Array.isArray(schema.anyOf)) {
    const variants = schema.anyOf.map((item) => schemaToTs(item, indent));
    return Array.from(new Set(variants)).join(" | ");
  }
  if (Array.isArray(schema.oneOf)) {
    const variants = schema.oneOf.map((item) => schemaToTs(item, indent));
    return Array.from(new Set(variants)).join(" | ");
  }
  if (Array.isArray(schema.enum) && schema.enum.length > 0) {
    return schema.enum.map((v) => JSON.stringify(v)).join(" | ");
  }

  switch (schema.type) {
    case "string":
      return "string";
    case "integer":
    case "number":
      return "number";
    case "boolean":
      return "boolean";
    case "null":
      return "null";
    case "array": {
      const itemType = schemaToTs(schema.items, indent);
      return itemType.includes("|") ? `Array<${itemType}>` : `${itemType}[]`;
    }
    case "object": {
      if (schema.properties && typeof schema.properties === "object") {
        const req = new Set(Array.isArray(schema.required) ? schema.required : []);
        const lines = ["{"];
        for (const [propName, propSchema] of Object.entries(schema.properties)) {
          const optional = req.has(propName) ? "" : "?";
          const propType = schemaToTs(propSchema, `${indent}  `);
          lines.push(`${indent}  ${JSON.stringify(propName)}${optional}: ${propType};`);
        }
        lines.push(`${indent}}`);
        return lines.join("\n");
      }
      if (schema.additionalProperties && typeof schema.additionalProperties === "object") {
        const valType = schemaToTs(schema.additionalProperties, indent);
        return `Record<string, ${valType}>`;
      }
      return "Record<string, unknown>";
    }
    default:
      return "Record<string, unknown>";
  }
}

function generateTypes(spec) {
  const schemas = spec?.components?.schemas ?? {};
  const paths = Object.keys(spec?.paths ?? {}).sort();
  const schemaNames = Object.keys(schemas).sort();

  const lines = [
    "/**",
    " * Auto-generated from ../docs/openapi.json by scripts/sync-openapi.mjs.",
    " * Do not edit manually; run `npm run sync:api` after backend OpenAPI changes.",
    " */",
    "",
    "export const OPENAPI_METADATA = {",
    `  title: ${JSON.stringify(spec?.info?.title ?? "AI Calling Agent API")},`,
    `  version: ${JSON.stringify(spec?.info?.version ?? "1.0.0")},`,
    `  pathCount: ${paths.length},`,
    `  schemaCount: ${schemaNames.length},`,
    "} as const;",
    "",
    "export const OPENAPI_PATHS = [",
    ...paths.map((p) => `  ${JSON.stringify(p)},`),
    "] as const;",
    "",
    "export type OpenApiPath = (typeof OPENAPI_PATHS)[number];",
    "",
  ];

  for (const name of schemaNames) {
    const schema = schemas[name];
    if (schema?.description) {
      lines.push(`/** ${String(schema.description).replace(/\*\//g, "* /")} */`);
    }
    const tsBody = schemaToTs(schema, "");
    if (tsBody.startsWith("{")) {
      lines.push(`export interface ${name} ${tsBody}`);
    } else {
      lines.push(`export type ${name} = ${tsBody};`);
    }
    lines.push("");
  }

  return `${lines.join("\n")}\n`;
}

if (!fs.existsSync(defaultSchemaPath)) {
  console.error(`OpenAPI schema not found at: ${defaultSchemaPath}`);
  process.exit(1);
}

const raw = fs.readFileSync(defaultSchemaPath, "utf8");
const spec = JSON.parse(raw);
const rendered = generateTypes(spec);

if (checkOnly) {
  if (!fs.existsSync(outputPath)) {
    console.error(`Missing generated file: ${outputPath}. Run \`npm run sync:api\`.`);
    process.exit(1);
  }
  const current = fs.readFileSync(outputPath, "utf8");
  if (current !== rendered) {
    console.error("OpenAPI types are out of date. Run `npm run sync:api`.");
    process.exit(1);
  }
  process.stdout.write(`OpenAPI types are up to date (${outputPath}).\n`);
  process.exit(0);
}

fs.mkdirSync(path.dirname(outputPath), { recursive: true });
fs.writeFileSync(outputPath, rendered, "utf8");
process.stdout.write(
  `Synced OpenAPI types (${Object.keys(spec.components?.schemas ?? {}).length} schemas, ${Object.keys(spec.paths ?? {}).length} paths) -> ${outputPath}\n`
);
