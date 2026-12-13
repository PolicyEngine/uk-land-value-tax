// Checks for files that follow schemas/constituency_results.v1.json.
//
// `validateAgainstSchema` implements the JSON Schema keywords that schema
// uses, and throws on any other keyword so a schema change cannot slip past
// it unchecked. Tests and the local preview script run it against the real
// schema file. The page itself runs the lighter `checkContractShape`, because
// the schema lives outside the dashboard folder that gets deployed.

const ANNOTATION_KEYWORDS = new Set(["$schema", "$id", "title", "description"]);
const SUPPORTED_KEYWORDS = new Set([
  ...ANNOTATION_KEYWORDS,
  "type",
  "const",
  "enum",
  "required",
  "properties",
  "additionalProperties",
  "items",
  "minItems",
  "uniqueItems",
  "minimum",
  "maximum",
  "pattern",
]);

function typeOf(value) {
  if (value === null) return "null";
  if (Array.isArray(value)) return "array";
  if (typeof value === "number") return Number.isInteger(value) ? "integer" : "number";
  return typeof value;
}

function matchesType(value, type) {
  const actual = typeOf(value);
  if (type === "number") return actual === "number" || actual === "integer";
  return actual === type;
}

function deepEqual(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

export function validateAgainstSchema(value, schema, path = "$") {
  const errors = [];
  for (const keyword of Object.keys(schema)) {
    if (!SUPPORTED_KEYWORDS.has(keyword)) {
      throw new Error(`Unsupported JSON Schema keyword "${keyword}" at ${path}`);
    }
  }

  if (schema.type !== undefined) {
    const types = Array.isArray(schema.type) ? schema.type : [schema.type];
    if (!types.some((type) => matchesType(value, type))) {
      errors.push(`${path}: expected ${types.join(" or ")}, got ${typeOf(value)}`);
      return errors;
    }
  }
  if ("const" in schema && !deepEqual(value, schema.const)) {
    errors.push(`${path}: expected ${JSON.stringify(schema.const)}`);
  }
  if (schema.enum && !schema.enum.some((option) => deepEqual(option, value))) {
    errors.push(`${path}: ${JSON.stringify(value)} is not one of ${JSON.stringify(schema.enum)}`);
  }
  if (typeof value === "number") {
    if (schema.minimum !== undefined && value < schema.minimum) {
      errors.push(`${path}: ${value} is below the minimum ${schema.minimum}`);
    }
    if (schema.maximum !== undefined && value > schema.maximum) {
      errors.push(`${path}: ${value} is above the maximum ${schema.maximum}`);
    }
  }
  if (typeof value === "string" && schema.pattern && !new RegExp(schema.pattern, "u").test(value)) {
    errors.push(`${path}: "${value}" does not match ${schema.pattern}`);
  }
  if (Array.isArray(value)) {
    if (schema.minItems !== undefined && value.length < schema.minItems) {
      errors.push(`${path}: needs at least ${schema.minItems} items`);
    }
    if (schema.uniqueItems) {
      const seen = new Set(value.map((item) => JSON.stringify(item)));
      if (seen.size !== value.length) {
        errors.push(`${path}: items are not unique`);
      }
    }
    if (schema.items) {
      value.forEach((item, index) => {
        errors.push(...validateAgainstSchema(item, schema.items, `${path}[${index}]`));
      });
    }
  }
  if (typeOf(value) === "object") {
    for (const key of schema.required ?? []) {
      if (!(key in value)) {
        errors.push(`${path}: missing required "${key}"`);
      }
    }
    const properties = schema.properties ?? {};
    for (const [key, child] of Object.entries(value)) {
      if (key in properties) {
        errors.push(...validateAgainstSchema(child, properties[key], `${path}.${key}`));
      } else if (schema.additionalProperties === false) {
        errors.push(`${path}: unexpected property "${key}"`);
      } else if (typeof schema.additionalProperties === "object") {
        errors.push(...validateAgainstSchema(child, schema.additionalProperties, `${path}.${key}`));
      }
    }
  }
  return errors;
}

export const CODE_PATTERN = /^(E14|W07|S14|N05)[0-9]{6}$/;

// A light check the page runs before drawing a file: enough to fail loudly on
// the wrong file, not a substitute for schema validation in tests.
export function checkContractShape(data) {
  const errors = [];
  if (typeOf(data) !== "object") {
    return ["The file is not a JSON object"];
  }
  if (data.schema_version !== "1") errors.push('schema_version is not "1"');
  if (data.geography !== "westminster_2024") errors.push('geography is not "westminster_2024"');
  if (typeof data.illustrative !== "boolean") errors.push("illustrative is not true or false");
  if (!Array.isArray(data.rows)) {
    errors.push("rows is not a list");
    return errors;
  }
  data.rows.forEach((row, index) => {
    if (typeOf(row) !== "object" || !CODE_PATTERN.test(row.code ?? "") || typeof row.name !== "string") {
      errors.push(`row ${index} has no valid code and name`);
    } else if (typeof row.withheld !== "boolean") {
      errors.push(`row ${index} (${row.code}) has no withheld flag`);
    }
  });
  return errors;
}

export function isIllustrative(data) {
  return data?.illustrative === true;
}
