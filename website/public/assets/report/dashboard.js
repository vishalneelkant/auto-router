(function () {
  "use strict";

  const MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December"
  ];
  const RATE_FIELDS = ["input", "output", "cache_read", "cache_write"];

  function numberValue(value) {
    if (value === null || typeof value === "boolean" || value === "") return null;
    if (typeof value !== "number" && typeof value !== "string") return null;
    if (typeof value === "string" && !value.trim()) return null;
    const number = Number(typeof value === "string" ? value.trim() : value);
    return Number.isFinite(number) ? number : null;
  }

  function firstNumber(event, ...keys) {
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(event, key)) {
        const value = numberValue(event[key]);
        if (value !== null) return value;
      }
    }
    return null;
  }

  function firstPresent(event, ...keys) {
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(event, key)) return event[key];
    }
    return null;
  }

  function booleanValue(value, trueValues = [], falseValues = []) {
    if (typeof value === "boolean") return value;
    if (typeof value === "number") return value !== 0;
    if (typeof value !== "string") return null;
    const normalized = value.trim().toLowerCase();
    if (trueValues.includes(normalized) || ["1", "true", "yes", "y", "on"].includes(normalized)) {
      return true;
    }
    if (falseValues.includes(normalized) || ["0", "false", "no", "n", "off"].includes(normalized)) {
      return false;
    }
    return null;
  }

  function eventBoolean(event, keys, trueValues = [], falseValues = []) {
    const value = firstPresent(event, ...keys);
    return value === null ? null : booleanValue(value, trueValues, falseValues);
  }

  function parseJsonLines(text) {
    const events = [];
    let nonEmptyLines = 0;
    let malformedLines = 0;
    const lines = String(text || "").replace(/^\uFEFF/, "").split(/\r?\n/);
    for (const line of lines) {
      if (!line.trim()) continue;
      nonEmptyLines += 1;
      try {
        const event = JSON.parse(line);
        if (event === null || typeof event !== "object" || Array.isArray(event)) {
          malformedLines += 1;
        } else {
          events.push(event);
        }
      } catch {
        malformedLines += 1;
      }
    }
    return { events, nonEmptyLines, malformedLines };
  }

  function stripYamlComment(line) {
    let quote = null;
    let escaped = false;
    for (let index = 0; index < line.length; index += 1) {
      const character = line[index];
      if (quote === '"' && character === "\\" && !escaped) {
        escaped = true;
        continue;
      }
      if (quote && character === quote && !escaped) {
        quote = null;
        continue;
      }
      if (!quote && (character === "'" || character === '"')) {
        quote = character;
        continue;
      }
      if (!quote && character === "#" && (index === 0 || /\s/.test(line[index - 1]))) {
        return line.slice(0, index);
      }
      escaped = false;
    }
    return line;
  }

  function yamlScalar(raw, lineNumber) {
    const value = raw.trim();
    if (!value) return "";
    if (value.startsWith('"')) {
      try {
        return JSON.parse(value);
      } catch {
        throw new Error(`Invalid quoted value on line ${lineNumber}.`);
      }
    }
    if (value.startsWith("'")) {
      if (!value.endsWith("'")) throw new Error(`Invalid quoted value on line ${lineNumber}.`);
      return value.slice(1, -1).replace(/''/g, "'");
    }
    if (/^(?:[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)$/.test(value)) {
      const number = Number(value);
      if (Number.isFinite(number)) return number;
    }
    if (/^(?:null|~)$/i.test(value)) return null;
    return value;
  }

  function parsePricingYaml(text) {
    const config = {};
    let section = null;
    let currentModel = null;
    const lines = String(text || "").replace(/^\uFEFF/, "").split(/\r?\n/);

    lines.forEach((rawLine, index) => {
      const lineNumber = index + 1;
      if (rawLine.includes("\t")) throw new Error(`Tabs are not supported on line ${lineNumber}.`);
      const line = stripYamlComment(rawLine).replace(/\s+$/, "");
      if (!line.trim()) return;

      const indentation = line.length - line.trimStart().length;
      const match = line.trim().match(/^([^:]+):(?:\s*(.*))?$/);
      if (!match) throw new Error(`Expected a key and value on line ${lineNumber}.`);
      const key = yamlScalar(match[1].trim(), lineNumber);
      if (typeof key !== "string") throw new Error(`Invalid key on line ${lineNumber}.`);
      const rawValue = match[2] || "";

      if (indentation === 0) {
        currentModel = null;
        if ((key === "models" || key === "aliases") && !rawValue) {
          section = key;
          config[key] = {};
          return;
        }
        section = null;
        config[key] = yamlScalar(rawValue, lineNumber);
        return;
      }

      if (indentation === 2 && section === "models") {
        if (rawValue) throw new Error(`Model ${key} must start a mapping on line ${lineNumber}.`);
        currentModel = key;
        config.models[key] = {};
        return;
      }

      if (indentation === 2 && section === "aliases") {
        if (!rawValue) throw new Error(`Alias ${key} has no target on line ${lineNumber}.`);
        config.aliases[key] = yamlScalar(rawValue, lineNumber);
        return;
      }

      if (indentation === 4 && section === "models" && currentModel) {
        if (!RATE_FIELDS.includes(key)) throw new Error(`Unsupported pricing field '${key}' on line ${lineNumber}.`);
        if (!rawValue) throw new Error(`Missing rate for ${key} on line ${lineNumber}.`);
        config.models[currentModel][key] = yamlScalar(rawValue, lineNumber);
        return;
      }

      throw new Error(`Unsupported YAML structure on line ${lineNumber}.`);
    });

    if (!config.models || typeof config.models !== "object" || Array.isArray(config.models)) {
      throw new Error("Pricing file must contain a 'models' mapping.");
    }
    if (typeof config.baseline_model !== "string" || !config.baseline_model.trim()) {
      throw new Error("Pricing file must contain a non-empty 'baseline_model'.");
    }
    for (const [name, values] of Object.entries(config.models)) {
      if (!values || typeof values !== "object" || Array.isArray(values)) {
        throw new Error(`Model '${name}' must contain a rate mapping.`);
      }
      for (const field of RATE_FIELDS) {
        const rate = numberValue(values[field]);
        if (rate === null || rate < 0) throw new Error(`Invalid ${field} rate for model '${name}'.`);
        values[field] = rate;
      }
    }
    if (!Object.prototype.hasOwnProperty.call(config.models, config.baseline_model)) {
      throw new Error(`Pricing baseline model is not configured: ${config.baseline_model}.`);
    }
    const aliases = config.aliases || {};
    if (typeof aliases !== "object" || Array.isArray(aliases)) {
      throw new Error("Pricing 'aliases' must be a mapping.");
    }
    for (const [alias, target] of Object.entries(aliases)) {
      if (!alias.trim() || Object.prototype.hasOwnProperty.call(config.models, alias) ||
        typeof target !== "string" || !Object.prototype.hasOwnProperty.call(config.models, target)) {
        throw new Error(`Pricing alias '${alias}' must map to a configured model.`);
      }
    }
    return {
      baseline_model: config.baseline_model.trim(),
      unit: String(config.unit || "credits_per_million_tokens"),
      models: config.models,
      aliases
    };
  }

  function isWriterEvent(event) {
    return event.profile === "bulk-writer" || event.route === "bulk-writer" ||
      event.operation === "generate";
  }

  function mergeEvents(metricsEvents, telemetryEvents) {
    const byId = new Map();
    const noId = [];
    for (const event of [...telemetryEvents, ...metricsEvents]) {
      const requestId = event.request_id;
      if (requestId) {
        const key = String(requestId);
        byId.set(key, Object.assign({}, byId.get(key) || {}, event));
      } else {
        noId.push(event);
      }
    }
    return [...byId.values(), ...noId];
  }

  function normalizeRecord(event, baselineModel) {
    const source = firstNumber(event, "estimated_source_tokens", "source_tokens");
    if (source === null) return null;

    const cacheHit = eventBoolean(event, ["cache_hit", "cache_result", "cache_state"],
      ["hit", "cache_hit", "cached"], ["miss", "cache_miss", "uncached"]);
    let workerInput = firstNumber(event, "worker_input_tokens");
    let workerOutput = firstNumber(event, "worker_output_tokens");
    if (cacheHit) {
      if (workerInput === null) workerInput = 0;
      if (workerOutput === null) workerOutput = 0;
    }
    if (workerInput === null || workerOutput === null) return null;

    let returned = firstNumber(event, "returned_summary_tokens", "summary_tokens", "primary_output_tokens");
    if (returned === null) {
      const primarySaved = firstNumber(event, "estimated_primary_tokens_saved");
      if (primarySaved !== null) returned = Math.max(source - primarySaved, 0);
    }
    if (returned === null) return null;

    const parentValue = firstPresent(event, "parent_model", "primary_model", "primary_model_name");
    const parentModel = parentValue !== null && String(parentValue).trim()
      ? String(parentValue).trim()
      : baselineModel;
    const profileValue = firstPresent(event, "profile", "operation", "route");
    const profile = String(profileValue || "unknown");
    const rawOperation = String(event.operation || "");
    const operation = rawOperation && rawOperation !== profile ? rawOperation : "unknown";

    const tokenField = (...keys) => firstNumber(event, ...keys) ?? 0;
    const generation = profile === "bulk-writer" || operation === "generate";
    const comparisonValues = [
      firstNumber(event, "direct_input_tokens"),
      firstNumber(event, "direct_output_tokens"),
      firstNumber(event, "parent_review_input_tokens"),
      firstNumber(event, "parent_application_output_tokens")
    ];
    const hasGenerationComparison = event.comparison_basis === "matched_generation" &&
      comparisonValues.every(value => value !== null && value >= 0);

    return {
      profile,
      operation,
      model: String(event.model || "unknown"),
      parentModel,
      cacheHit,
      source,
      workerInput,
      workerOutput,
      returned,
      workerCacheRead: tokenField("worker_cache_read_tokens", "cache_read_tokens"),
      workerCacheWrite: tokenField("worker_cache_write_tokens", "cache_write_tokens"),
      parentCacheRead: tokenField("parent_cache_read_tokens"),
      parentCacheWrite: tokenField("parent_cache_write_tokens"),
      directInput: comparisonValues[0],
      directOutput: comparisonValues[1],
      parentReviewInput: comparisonValues[2],
      parentApplicationOutput: comparisonValues[3],
      generation,
      hasGenerationComparison
    };
  }

  function modelRates(pricing, name) {
    if (!pricing || !name) return null;
    const resolved = Object.prototype.hasOwnProperty.call(pricing.aliases, name)
      ? pricing.aliases[name]
      : name;
    return pricing.models[resolved] || null;
  }

  function pricedInputTokens(tokens, cacheReadTokens, cacheWriteTokens, rates) {
    const cacheRead = Math.min(Math.max(cacheReadTokens, 0), tokens);
    const cacheWrite = Math.min(Math.max(cacheWriteTokens, 0), tokens - cacheRead);
    const regular = tokens - cacheRead - cacheWrite;
    return (regular * rates.input + cacheRead * rates.cache_read + cacheWrite * rates.cache_write) / 1_000_000;
  }

  function creditRecord(record, pricing) {
    if (record.generation && !record.hasGenerationComparison) return null;
    const workerRates = modelRates(pricing, record.model);
    const parentRates = modelRates(pricing, record.parentModel);
    if (!workerRates || !parentRates) return null;

    let direct;
    let routed;
    if (record.generation) {
      direct = (record.directInput * parentRates.input + record.directOutput * parentRates.output) / 1_000_000;
      routed = (record.workerInput * workerRates.input + record.workerOutput * workerRates.output +
        record.parentReviewInput * parentRates.input +
        record.parentApplicationOutput * parentRates.output) / 1_000_000;
    } else {
      direct = pricedInputTokens(record.source, record.parentCacheRead, record.parentCacheWrite, parentRates) +
        record.returned * parentRates.output / 1_000_000;
      routed = pricedInputTokens(record.workerInput, record.workerCacheRead, record.workerCacheWrite, workerRates) +
        record.workerOutput * workerRates.output / 1_000_000 +
        record.returned * parentRates.output / 1_000_000;
    }
    return { direct_credits: direct, routed_credits: routed, credits_saved: direct - routed };
  }

  function diagnoseMissingFields(events) {
    const missing = {
      missing_source_tokens: 0,
      missing_worker_input_tokens: 0,
      missing_returned_summary_tokens: 0
    };
    for (const event of events) {
      if (isWriterEvent(event) &&
        ["profile_recommendation", "route_attempt", "route_result"].includes(event.event_type) &&
        firstNumber(event, "estimated_source_tokens", "source_tokens") === null) continue;

      const source = firstNumber(event, "estimated_source_tokens", "source_tokens");
      if (source === null) {
        missing.missing_source_tokens += 1;
        continue;
      }
      const cacheHit = eventBoolean(event, ["cache_hit", "cache_result", "cache_state"],
        ["hit", "cache_hit", "cached"], ["miss", "cache_miss", "uncached"]);
      let workerInput = firstNumber(event, "worker_input_tokens");
      let workerOutput = firstNumber(event, "worker_output_tokens");
      if (cacheHit) {
        if (workerInput === null) workerInput = 0;
        if (workerOutput === null) workerOutput = 0;
      }
      if (workerInput === null || workerOutput === null) {
        missing.missing_worker_input_tokens += 1;
        continue;
      }
      let returned = firstNumber(event, "returned_summary_tokens", "summary_tokens", "primary_output_tokens");
      if (returned === null) {
        const primarySaved = firstNumber(event, "estimated_primary_tokens_saved");
        if (primarySaved !== null) returned = Math.max(source - primarySaved, 0);
      }
      if (returned === null) missing.missing_returned_summary_tokens += 1;
    }
    return missing;
  }

  function creditsSummary(events, pricing) {
    const records = events.map(event => normalizeRecord(event, pricing && pricing.baseline_model))
      .filter(record => record !== null);
    const missingComparison = records.filter(record =>
      record.generation && !record.hasGenerationComparison).length;
    const priced = records.map(record => ({ record, credits: creditRecord(record, pricing) }));
    const pricedRecords = priced.filter(item => item.credits !== null);
    const missingPricing = priced.filter(({ record, credits }) =>
      (!record.generation || record.hasGenerationComparison) &&
      (!pricing || !modelRates(pricing, record.model) || !modelRates(pricing, record.parentModel))).length;
    const unpricedModels = new Set();
    for (const { record, credits } of priced) {
      if (
        !pricing ||
        credits !== null ||
        (record.generation && !record.hasGenerationComparison)
      ) continue;
      if (!modelRates(pricing, record.model)) unpricedModels.add(record.model || "unknown worker model");
      if (!modelRates(pricing, record.parentModel)) unpricedModels.add(record.parentModel || "unknown parent model");
    }
    const direct = pricedRecords.reduce((sum, item) => sum + item.credits.direct_credits, 0);
    const routed = pricedRecords.reduce((sum, item) => sum + item.credits.routed_credits, 0);
    const saved = direct - routed;
    return {
      records: pricedRecords.length,
      direct_credits: pricedRecords.length ? direct : null,
      routed_credits: pricedRecords.length ? routed : null,
      credits_saved: pricedRecords.length ? saved : null,
      savings_percent: pricedRecords.length && direct ? saved / direct * 100 : null,
      records_missing_model_pricing: missingPricing,
      records_missing_generation_comparison: missingComparison,
      unpriced_models: [...unpricedModels].sort()
    };
  }

  function monthFromTimestamp(value) {
    if (typeof value !== "string") return null;
    const match = value.match(/^(\d{4})-(\d{2})/);
    if (!match || !Number.isFinite(Date.parse(value))) return null;
    const month = Number(match[2]);
    return month >= 1 && month <= 12 ? month : null;
  }

  function mergeReadResults(metricsRead, telemetryRead) {
    if (!metricsRead) return telemetryRead ? telemetryRead.events.slice() : [];
    if (!telemetryRead) return metricsRead.events.slice();
    return mergeEvents(metricsRead.events, telemetryRead.events);
  }

  function buildDashboardModel({ metricsText, telemetryText, pricingText }) {
    const metricsRead = metricsText === null ? null : parseJsonLines(metricsText);
    const telemetryRead = telemetryText === null ? null : parseJsonLines(telemetryText);
    const events = mergeReadResults(metricsRead, telemetryRead);
    const nonEmptyLines = (metricsRead ? metricsRead.nonEmptyLines : 0) +
      (telemetryRead ? telemetryRead.nonEmptyLines : 0);
    const malformedLines = (metricsRead ? metricsRead.malformedLines : 0) +
      (telemetryRead ? telemetryRead.malformedLines : 0);
    let pricing = null;
    let pricingError = null;
    if (pricingText !== null) {
      try {
        pricing = parsePricingYaml(pricingText);
      } catch (error) {
        pricingError = error.message;
      }
    } else {
      pricingError = "Select the model pricing YAML file to calculate credit savings.";
    }

    const credits = creditsSummary(events, pricing);
    const warnings = [];
    if (pricingError) warnings.push(`Pricing unavailable: ${pricingError}`);
    if (events.length === 0) warnings.push("No metrics recorded yet. Run Auto Router to begin collecting history.");
    if (credits.records_missing_model_pricing) {
      const models = credits.unpriced_models.join(", ") || "unknown models";
      warnings.push(`${credits.records_missing_model_pricing} record(s) were excluded because model pricing is missing for: ${models}.`);
    }
    if (credits.records_missing_generation_comparison) {
      warnings.push(`${credits.records_missing_generation_comparison} writer record(s) have no matched generation comparison, so their savings are unavailable.`);
    }
    const missingFields = diagnoseMissingFields(events);
    const missingTotal = Object.values(missingFields).reduce((sum, count) => sum + count, 0);
    if (missingTotal) {
      warnings.push(`${missingTotal} event(s) are missing complete token data and are excluded from token accounting.`);
    }
    if (malformedLines) {
      warnings.push(`${malformedLines} non-empty metrics or telemetry line(s) could not be parsed.`);
    }

    const cacheHits = events.reduce((count, event) => {
      const value = eventBoolean(event, ["cache_hit", "cache_result", "cache_state"],
        ["hit", "cache_hit", "cached", "cache_hit_success"], ["miss", "cache_miss", "uncached"]);
      return count + (value === true ? 1 : 0);
    }, 0);
    const trendEvents = new Map();
    for (const event of events) {
      const month = monthFromTimestamp(event.timestamp);
      if (month) {
        if (!trendEvents.has(month)) trendEvents.set(month, []);
        trendEvents.get(month).push(event);
      }
    }
    const trend = [...trendEvents.keys()].sort((left, right) => left - right)
      .map(month => ({
        month: MONTH_NAMES[month - 1],
        ...creditsSummary(trendEvents.get(month), pricing)
      }));

    return {
      event_count: events.length,
      credits,
      cache_hit_count: cacheHits,
      trend,
      warnings,
      data_quality: {
        input_lines: nonEmptyLines,
        parsed_events: events.length,
        malformed_lines: malformedLines,
        events_missing_complete_token_data: missingTotal,
        ...missingFields
      },
      pricing
    };
  }

  function parseDashboardBootstrap(text) {
    if (typeof text !== "string" || !text.trim()) return null;
    const data = JSON.parse(text);
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("Local dashboard data must be an object.");
    }
    for (const field of ["metricsText", "telemetryText", "pricingText"]) {
      if (data[field] !== null && typeof data[field] !== "string") {
        throw new Error(`Local dashboard ${field} must be text or null.`);
      }
    }
    const sourceNames = data.sourceNames === undefined ? [] : data.sourceNames;
    const loadWarnings = data.loadWarnings === undefined ? [] : data.loadWarnings;
    if (!Array.isArray(sourceNames) || sourceNames.some(name => typeof name !== "string")) {
      throw new Error("Local dashboard source names must be a list of strings.");
    }
    if (!Array.isArray(loadWarnings) || loadWarnings.some(warning => typeof warning !== "string")) {
      throw new Error("Local dashboard warnings must be a list of strings.");
    }
    return {
      metricsText: data.metricsText,
      telemetryText: data.telemetryText,
      pricingText: data.pricingText,
      sourceNames,
      loadWarnings
    };
  }

  function formatCredits(credits) {
    const value = numberValue(credits);
    if (value === null) return "N/A";
    const unit = Math.abs(value) === 1 ? "credit" : "credits";
    return `${value.toLocaleString(undefined, { maximumFractionDigits: 4 })} ${unit}`;
  }

  function escapeXml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  function formatShareSnippet(model, siteUrl = "https://auto-router.duckdns.org") {
    if (!model || !model.credits || model.credits.credits_saved === null || model.event_count <= 0) {
      return "";
    }
    const percent = model.credits.savings_percent === null
      ? null
      : `${model.credits.savings_percent.toFixed(1)}%`;
    const saved = formatCredits(model.credits.credits_saved);
    const events = model.event_count.toLocaleString();
    const headline = percent
      ? `Saved ~${percent} (${saved} est.) across ${events} routed events with Auto Router.`
      : `Saved ${saved} (est.) across ${events} routed events with Auto Router.`;
    return (
      `${headline} Keeping large reads off my primary AI coding model — 100% local, zero extra API keys.\n\n` +
      `${siteUrl.replace(/\/+$/, "")}/savings-report`
    );
  }

  function buildShareCardSvg(model, siteLabel = "auto-router.duckdns.org") {
    const creditsSaved = model && model.credits ? formatCredits(model.credits.credits_saved) : "N/A";
    const savingsRate = model && model.credits && model.credits.savings_percent !== null
      ? `${model.credits.savings_percent.toFixed(1)}%`
      : "N/A";
    const events = model ? model.event_count.toLocaleString() : "0";
    const cacheHits = model ? model.cache_hit_count.toLocaleString() : "0";
    const directCredits = model && model.credits ? formatCredits(model.credits.direct_credits) : "N/A";
    const routedCredits = model && model.credits ? formatCredits(model.credits.routed_credits) : "N/A";

    return [
      '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">',
      "<defs>",
      '<linearGradient id="bg" x1="0" y1="0" x2="1200" y2="630" gradientUnits="userSpaceOnUse">',
      '<stop offset="0%" stop-color="#11121b"/>',
      '<stop offset="100%" stop-color="#1b1c2e"/>',
      "</linearGradient>",
      '<linearGradient id="accent" x1="0" y1="0" x2="1" y2="1">',
      '<stop offset="0%" stop-color="#9fa3fc"/>',
      '<stop offset="100%" stop-color="#6052e5"/>',
      "</linearGradient>",
      "</defs>",
      '<rect width="1200" height="630" rx="28" fill="url(#bg)"/>',
      '<rect x="44" y="44" width="1112" height="542" rx="22" fill="#171826" stroke="#2c2f4a" stroke-width="2"/>',
      '<rect x="76" y="78" width="44" height="44" rx="12" fill="url(#accent)"/>',
      '<text x="98" y="109" fill="#ffffff" font-family="system-ui,-apple-system,sans-serif" font-size="24" font-weight="800" text-anchor="middle">A</text>',
      '<text x="136" y="108" fill="#f3f4ff" font-family="system-ui,-apple-system,sans-serif" font-size="26" font-weight="700">Auto Router · Savings Report</text>',
      '<rect x="920" y="80" width="204" height="38" rx="19" fill="#232645" stroke="#454a7e"/>',
      '<text x="1022" y="104" fill="#b7bbff" font-family="system-ui,-apple-system,sans-serif" font-size="15" font-weight="700" text-anchor="middle">LOCAL TELEMETRY</text>',
      '<text x="76" y="190" fill="#9ca2c5" font-family="system-ui,-apple-system,sans-serif" font-size="18" font-weight="600">ESTIMATED SAVINGS RATE</text>',
      `<text x="76" y="290" fill="#9fa3fc" font-family="system-ui,-apple-system,sans-serif" font-size="96" font-weight="800">${escapeXml(savingsRate)}</text>`,
      `<text x="76" y="340" fill="#e5e7f7" font-family="system-ui,-apple-system,sans-serif" font-size="26" font-weight="600">${escapeXml(creditsSaved)} saved vs. direct baseline</text>`,
      '<rect x="76" y="390" width="320" height="122" rx="16" fill="#1e2034" stroke="#2c3050"/>',
      '<text x="100" y="428" fill="#9ca2c5" font-family="system-ui,-apple-system,sans-serif" font-size="15" font-weight="600">DIRECT BASELINE</text>',
      `<text x="100" y="476" fill="#f5f6ff" font-family="system-ui,-apple-system,sans-serif" font-size="30" font-weight="700">${escapeXml(directCredits)}</text>`,
      '<rect x="424" y="390" width="320" height="122" rx="16" fill="#1e2034" stroke="#2c3050"/>',
      '<text x="448" y="428" fill="#9ca2c5" font-family="system-ui,-apple-system,sans-serif" font-size="15" font-weight="600">ROUTED COST</text>',
      `<text x="448" y="476" fill="#5ce1b8" font-family="system-ui,-apple-system,sans-serif" font-size="30" font-weight="700">${escapeXml(routedCredits)}</text>`,
      '<rect x="772" y="390" width="352" height="122" rx="16" fill="#1e2034" stroke="#2c3050"/>',
      '<text x="796" y="428" fill="#9ca2c5" font-family="system-ui,-apple-system,sans-serif" font-size="15" font-weight="600">EVENTS · CACHE HITS</text>',
      `<text x="796" y="476" fill="#f5f6ff" font-family="system-ui,-apple-system,sans-serif" font-size="30" font-weight="700">${escapeXml(events)} · ${escapeXml(cacheHits)}</text>`,
      `<text x="76" y="556" fill="#7f85a8" font-family="system-ui,-apple-system,sans-serif" font-size="16">Estimates from configured model rates · ${escapeXml(siteLabel)}</text>`,
      "</svg>"
    ].join("");
  }

  const api = {
    buildDashboardModel,
    buildShareCardSvg,
    formatCredits,
    formatShareSnippet,
    mergeEvents,
    parseJsonLines,
    parseDashboardBootstrap,
    parsePricingYaml
  };

  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof window === "undefined" || typeof document === "undefined") return;
  window.AutoRouterDashboard = api;

  const inputs = {
    metrics: document.getElementById("metrics-file"),
    telemetry: document.getElementById("telemetry-file"),
    pricing: document.getElementById("pricing-file")
  };
  const selectedFiles = { metrics: null, telemetry: null, pricing: null };
  let loadedFileNames = [];
  let latestModel = null;
  const refreshButton = document.getElementById("refresh-button");
  const status = document.getElementById("refresh-status");
  const sharePanel = document.getElementById("share-panel");
  const sharePreview = document.getElementById("share-preview");
  const shareXLink = document.getElementById("share-x-link");
  const copyShareButton = document.getElementById("copy-share-button");
  const downloadCardButton = document.getElementById("download-card-button");
  const shareStatus = document.getElementById("share-status");

  function updateFile(role, file) {
    selectedFiles[role] = file || null;
    const label = document.getElementById(`${role}-file-name`);
    label.textContent = file ? file.name : "No file selected";
    label.classList.toggle("has-file", Boolean(file));
    refreshButton.disabled = !selectedFiles.metrics || !selectedFiles.pricing;
    status.dataset.state = "";
    status.textContent = refreshButton.disabled
      ? "Choose the metrics and pricing files, then refresh to calculate savings."
      : "Files ready. Refresh to calculate savings.";
  }

  Object.entries(inputs).forEach(([role, input]) => {
    input.addEventListener("change", () => updateFile(role, input.files[0]));
    const dropTarget = document.querySelector(`[data-file-role="${role}"]`);
    ["dragenter", "dragover"].forEach(eventName => {
      dropTarget.addEventListener(eventName, event => {
        event.preventDefault();
        dropTarget.classList.add("is-dragging");
      });
    });
    ["dragleave", "drop"].forEach(eventName => {
      dropTarget.addEventListener(eventName, event => {
        event.preventDefault();
        dropTarget.classList.remove("is-dragging");
      });
    });
    dropTarget.addEventListener("drop", event => {
      const file = event.dataTransfer && event.dataTransfer.files[0];
      if (file) updateFile(role, file);
    });
  });

  function svgElement(name, attributes = {}) {
    const element = document.createElementNS("http://www.w3.org/2000/svg", name);
    Object.entries(attributes).forEach(([key, value]) => element.setAttribute(key, String(value)));
    return element;
  }

  function renderComparison(credits) {
    const target = document.getElementById("cost-comparison");
    target.replaceChildren();
    const rows = [
      ["Direct estimate", credits.direct_credits, "direct"],
      ["Routed estimate", credits.routed_credits, "routed"]
    ];
    const values = rows.map(([, value]) => value === null ? 0 : value);
    const max = Math.max(0.000001, ...values.map(Math.abs));
    rows.forEach(([label, creditsValue, kind], index) => {
      const row = document.createElement("div");
      row.className = "comparison-row";
      const title = document.createElement("span");
      title.className = "comparison-label";
      title.textContent = label;
      const track = document.createElement("div");
      track.className = "bar-track";
      const bar = document.createElement("div");
      bar.className = `bar ${kind}`;
      const value = values[index];
      bar.style.width = creditsValue === null ? "0%" : `${Math.max(0, value / max * 100)}%`;
      track.append(bar);
      const amount = document.createElement("strong");
      amount.className = "comparison-amount";
      amount.textContent = formatCredits(creditsValue);
      row.append(title, track, amount);
      target.append(row);
    });
  }

  function renderTrend(rows) {
    const svg = document.getElementById("trend");
    svg.replaceChildren();
    if (!rows.length) {
      svg.setAttribute("viewBox", "0 0 760 240");
      svg.style.width = "100%";
      svg.removeAttribute("width");
      const text = svgElement("text", { x: 18, y: 34, class: "chart-empty" });
      text.textContent = "No timestamped savings history to chart yet.";
      svg.append(text);
      return;
    }

    const values = rows.map(row => row.credits_saved).filter(value => value !== null && Number.isFinite(value));
    const max = Math.max(1, ...values.map(Math.abs));
    const availableWidth = svg.parentElement.clientWidth;
    const width = Math.max(availableWidth, rows.length * 60 + 28);
    const baseline = 139;
    const chartHeight = 86;
    svg.setAttribute("viewBox", `0 0 ${width} 240`);
    svg.style.width = `${width}px`;
    svg.append(svgElement("line", {
      x1: 0, x2: width, y1: baseline, y2: baseline, stroke: "#d9d8e2", "stroke-width": 1
    }));
    rows.forEach((row, index) => {
      const x = index * 60 + 14;
      const value = row.credits_saved;
      if (value !== null && Number.isFinite(value)) {
        const barHeight = Math.max(1, Math.abs(value) / max * chartHeight);
        const rect = svgElement("rect", {
          x, y: value >= 0 ? baseline - barHeight : baseline, width: 32, height: barHeight,
          rx: 5, fill: value >= 0 ? "#8474e3" : "#df747b"
        });
        const title = svgElement("title");
        title.textContent = `${row.month}: ${formatCredits(value)}`;
        rect.append(title);
        svg.append(rect);
      }
      const label = svgElement("text", { x: x + 16, y: 166, "text-anchor": "middle" });
      label.textContent = row.month;
      svg.append(label);
    });
  }

  function renderWarnings(warnings) {
    const panel = document.getElementById("warnings-panel");
    const list = document.getElementById("warnings");
    list.replaceChildren();
    warnings.forEach(warning => {
      const item = document.createElement("li");
      item.textContent = warning;
      list.append(item);
    });
    panel.hidden = warnings.length === 0;
  }

  function renderSourceSummary() {
    document.getElementById("source-summary").textContent = loadedFileNames.length
      ? loadedFileNames.join(" · ")
      : "No files loaded.";
  }

  function renderSharePanel(model) {
    if (!sharePanel) return;
    const origin = window.location && /^https?:/.test(window.location.origin)
      ? window.location.origin
      : "https://auto-router.duckdns.org";
    const snippet = formatShareSnippet(model, origin);
    const hasShareable = Boolean(snippet);
    sharePanel.hidden = !hasShareable;
    if (!hasShareable) return;
    if (sharePreview) sharePreview.textContent = snippet;
    if (shareXLink) {
      shareXLink.setAttribute("href", `https://x.com/intent/tweet?text=${encodeURIComponent(snippet)}`);
    }
    if (shareStatus) {
      shareStatus.dataset.state = "";
      shareStatus.textContent = "No file paths, prompts, or secrets are included.";
    }
  }

  function triggerDownload(url, filename) {
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
  }

  function downloadShareCard() {
    if (!latestModel) return;
    const svg = buildShareCardSvg(latestModel);
    const svgBlob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
    const svgUrl = URL.createObjectURL(svgBlob);
    const canvas = document.createElement("canvas");
    if (typeof canvas.getContext === "function" && typeof Image !== "undefined") {
      const image = new Image();
      image.onload = () => {
        canvas.width = 1200;
        canvas.height = 630;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(image, 0, 0);
        URL.revokeObjectURL(svgUrl);
        if (typeof canvas.toBlob === "function") {
          canvas.toBlob(pngBlob => {
            if (!pngBlob) return;
            const pngUrl = URL.createObjectURL(pngBlob);
            triggerDownload(pngUrl, "auto-router-savings-card.png");
            setTimeout(() => URL.revokeObjectURL(pngUrl), 1000);
          }, "image/png");
        } else {
          triggerDownload(canvas.toDataURL("image/png"), "auto-router-savings-card.png");
        }
        if (shareStatus) {
          shareStatus.dataset.state = "success";
          shareStatus.textContent = "Downloaded auto-router-savings-card.png.";
        }
      };
      image.onerror = () => {
        triggerDownload(svgUrl, "auto-router-savings-card.svg");
        setTimeout(() => URL.revokeObjectURL(svgUrl), 1000);
      };
      image.src = svgUrl;
      return;
    }
    triggerDownload(svgUrl, "auto-router-savings-card.svg");
    setTimeout(() => URL.revokeObjectURL(svgUrl), 1000);
  }

  function renderDashboard(model, sourceWarnings = []) {
    latestModel = model;
    document.getElementById("savings").textContent = formatCredits(model.credits.credits_saved);
    document.getElementById("savings-rate").textContent = model.credits.savings_percent === null
      ? "N/A"
      : `${model.credits.savings_percent.toFixed(2)}%`;
    document.getElementById("event-count").textContent = model.event_count.toLocaleString();
    document.getElementById("cache-hits").textContent = model.cache_hit_count.toLocaleString();
    document.getElementById("history-empty-state").hidden = model.event_count > 0;
    renderComparison(model.credits);
    renderTrend(model.trend);
    renderWarnings([...model.warnings, ...sourceWarnings]);
    renderSharePanel(model);
    renderSourceSummary();
  }

  async function refreshDashboard() {
    refreshButton.disabled = true;
    status.dataset.state = "";
    status.textContent = "Reading selected files...";
    try {
      const fileNames = [
        `Metrics: ${selectedFiles.metrics.name}`,
        ...(selectedFiles.telemetry ? [`Telemetry: ${selectedFiles.telemetry.name}`] : []),
        `Pricing: ${selectedFiles.pricing.name}`
      ];
      const [metricsText, telemetryText, pricingText] = await Promise.all([
        selectedFiles.metrics.text(),
        selectedFiles.telemetry ? selectedFiles.telemetry.text() : Promise.resolve(null),
        selectedFiles.pricing.text()
      ]);
      const model = buildDashboardModel({ metricsText, telemetryText, pricingText });
      loadedFileNames = fileNames;
      renderDashboard(model);
      status.dataset.state = model.warnings.length ? "" : "success";
      status.textContent = `Refreshed ${new Date().toLocaleString()}. ${model.event_count.toLocaleString()} event(s) analyzed.`;
    } catch (error) {
      status.dataset.state = "error";
      status.textContent = `Could not read the selected files: ${error.message}`;
    } finally {
      refreshButton.disabled = !selectedFiles.metrics || !selectedFiles.pricing;
    }
  }

  function loadInitialDashboard() {
    try {
      const initialData = parseDashboardBootstrap(
        document.getElementById("dashboard-bootstrap").textContent
      );
      if (!initialData) {
        document.getElementById("history-empty-state").hidden = false;
        status.textContent = "No local history was provided. Choose files above to load a report.";
        return;
      }

      const model = buildDashboardModel(initialData);
      loadedFileNames = initialData.sourceNames;
      renderDashboard(model, initialData.loadWarnings);
      const warningCount = model.warnings.length + initialData.loadWarnings.length;
      status.dataset.state = warningCount ? "" : "success";
      status.textContent = model.event_count
        ? `Loaded ${model.event_count.toLocaleString()} event(s) from local Auto Router history.`
        : "No local history found. Run Auto Router to create history, or load files above.";
    } catch (error) {
      document.getElementById("history-empty-state").hidden = false;
      status.dataset.state = "error";
      status.textContent = `Could not load local dashboard data: ${error.message}`;
    }
  }

  if (copyShareButton) {
    copyShareButton.addEventListener("click", async () => {
      if (!sharePreview || !sharePreview.textContent) return;
      try {
        if (navigator.clipboard) {
          await navigator.clipboard.writeText(sharePreview.textContent);
        }
        if (shareStatus) {
          shareStatus.dataset.state = "success";
          shareStatus.textContent = "Share summary copied to clipboard.";
        }
      } catch {
        if (shareStatus) {
          shareStatus.dataset.state = "error";
          shareStatus.textContent = "Copy failed — select the text above manually.";
        }
      }
    });
  }
  if (downloadCardButton) {
    downloadCardButton.addEventListener("click", downloadShareCard);
  }
  refreshButton.addEventListener("click", refreshDashboard);
  loadInitialDashboard();
})();
