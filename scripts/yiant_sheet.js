// Load this local expression in the Codex tool runtime. No network client or OAuth file is needed.
(async function openYiant(tools, skillDir, live = false) {
  const requireState = (ok, message) => { if (!ok) throw new Error(message) }
  const execute = (cmd, opts) => tools.exec_command({cmd, workdir: skillDir, ...opts})
  const config = await execute("python3 scripts/yiant_config.py")
  requireState(config.exit_code === 0, "Cannot load the installed Yiant configuration")
  const {id, gid, host, headers} = JSON.parse(config.output)
  const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b)
  const siteURL = x => typeof x === "string" && x.startsWith("https://" + host + "/")
    && !/[\s\\#\x00-\x1f\x7f]/.test(x)
  const read = async (action, args = {}) => {
    const call = tools["mcp__codex_apps__google_drive_" + action]
    const response = await call({spreadsheet_id: id, ...args})
    requireState(!response.isError && response.structuredContent, "Cannot confirm Sheet operation: " + action)
    return response.structuredContent
  }
  async function values(...ranges) {
    const {valueRanges} = await read("get_spreadsheet_ranges", {
      ranges: ranges.map(range => ({sheet_name: host, range}))
    })
    requireState(valueRanges?.length === ranges.length, "Missing Sheet range")
    return valueRanges.map(item => item.values || [])
  }
  async function layout() {
    const meta = await read("get_spreadsheet_metadata")
    const props = meta.sheets?.find(s => s.properties?.sheetId === gid)?.properties
    requireState(meta.spreadsheetId === id && props?.title === host && !props.hidden
      && props.sheetType === "GRID" && props.gridProperties.columnCount >= 8,
      "Yiant workbook or visible site tab mismatch")
    const heading = await read("get_spreadsheet_range", {sheet_name: host, range: "A1:H1"})
    requireState(equal(heading.values?.[0], headers), "Unexpected Yiant headers")
    return props.gridProperties.rowCount
  }
  const fields = (xs, n) => Array.from({length: n}, (_, j) => xs?.[j] ?? "")
  function candidate(row, source, result) {
    const data = fields(source, 4)
    const [status, time, article] = fields(result, 3)
    if (status !== "" || data.every(x => x === "")) return null
    requireState(time === "" && article === "", "Existing publication evidence on blank-status row " + row)
    requireState(data.every(x => typeof x === "string" && x.trim()) && siteURL(data[3]),
      "Incomplete row or unexpected product URL at row " + row)
    return {row, keyword: data[0], country: data[1], customer: data[2], product: data[3]}
  }
  async function next() {
    const last = await layout()
    for (let start = 2; start <= last; start += 100) {
      const end = Math.min(last, start + 99)
      const [rows, results] = await values("A" + start + ":D" + end, "F" + start + ":H" + end)
      for (let i = 0; i < rows.length; i++) {
        const job = candidate(start + i, rows[i], results[i])
        if (job) return job
      }
    }
    return null
  }
  if (live !== true) return {next}

  function claimText(run) {
    requireState(typeof run === "string" && /^[A-Za-z0-9_-]{1,96}$/.test(run), "Invalid run ID")
    return "处理中:" + run
  }
  async function check(job, status) {
    const r = job.row
    const last = await layout()
    requireState(Number.isInteger(r) && r >= 2 && r <= last, "Invalid source row")
    const [input, state] = await values("A" + r + ":D" + r, "F" + r + ":H" + r)
    const expected = [job.keyword, job.country, job.customer, job.product]
    requireState(equal(input[0], expected) && siteURL(job.product)
      && equal(fields(state[0], 3), [status, "", ""]), "Source row or ownership changed")
    const cells = await read("get_spreadsheet_cells", {
      ranges: ["'" + host + "'!F" + r + ":H" + r],
      cell_fields: "userEnteredValue,effectiveValue,formattedValue,dataValidation"
    })
    const sheet = cells.sheets?.[0]
    const grid = sheet?.data?.[0]
    requireState(cells.spreadsheetId === id && sheet?.properties?.sheetId === gid
      && sheet.properties.title === host && grid?.startRow === r - 1 && grid.startColumn === 5,
      "Cannot confirm write coordinates")
    const entries = grid.rowData?.[0]?.values ?? []
    requireState(entries.every(c => !c.dataValidation && !c.userEnteredValue?.formulaValue)
      && equal(fields(entries.map(c => c.userEnteredValue?.stringValue ?? c.effectiveValue?.stringValue
        ?? c.formattedValue ?? ""), 3), [status, "", ""]),
      "Status cells changed, contain formulas or have validation rules. Inspect before writing")
  }
  async function write(job, status, output) {
    await check(job, status)
    const row = job.row
    const updateCells = {
      range: {sheetId: gid, startRowIndex: row - 1, endRowIndex: row,
        startColumnIndex: 5, endColumnIndex: 5 + output.length},
      rows: [{values: output.map(stringValue => ({userEnteredValue: {stringValue}}))}],
      fields: "userEnteredValue"
    }
    // If a write response is lost, reconcile by reading. Never replay a write speculatively.
    try {
      await read("batch_update_spreadsheet", {requests: [{updateCells}]})
    } catch (_) { /* readback is authoritative */ }
    const [source, state] = await values("A" + row + ":D" + row, "F" + row + ":H" + row)
    requireState(equal(source[0], [job.keyword, job.country, job.customer, job.product])
      && equal(fields(state[0], 3), fields(output, 3)), "Unconfirmed write. Stop and reconcile")
    return {row, status: output[0], time: output[1], article: output[2]}
  }
  async function claim(job, run) {
    const first = await next()
    requireState(job && first && Object.keys(first).every(k => first[k] === job[k]), "First pending job changed")
    return write(job, "", [claimText(run)])
  }
  const quote = s => "'" + s.replace(/'/g, "'\\''") + "'"
  async function submit(job, run, dir) {
    const status = claimText(run)
    requireState(dir.startsWith("/") && dir.endsWith("/" + run + "/row-" + job.row), "Wrong row directory")
    const root = quote(dir)
    const readJSON = async file => {
      const command = file === "product-discovery.json"
        ? "python3 scripts/yiant_config.py --discovery " : "cat "
      const res = await execute(command + root + "/" + file, {max_output_tokens: 24000})
      requireState(res.exit_code === 0, "Missing " + file)
      return JSON.parse(res.output)
    }
    const {valid, upload} = await readJSON("validation.json")
    requireState(valid === true && upload?.site_host === host &&
      upload.seed === [run, host, job.row, job.keyword].join("|") &&
      upload.target_country === job.country && upload.target_customer === job.customer,
      "Validation is for a different job")
    const discovery = await readJSON("product-discovery.json")
    requireState(discovery.run_id === run && discovery.site_host === host
      && Array.isArray(discovery.seed_urls) && discovery.seed_urls.includes(job.product),
      "Product discovery is for a different job")
    await check(job, status)
    const command = "exec python3 scripts/publish_article.py --site-host " + host +
      " --sheet-key --validated-dir " + root
    let proc = await execute(command, {tty: true, yield_time_ms: 750})
    let sent = false
    try {
      for (let i = 0; i < 10 && proc.session_id && !proc.output.endsWith("Publishing key: "); i++) {
        proc = await tools.write_stdin({session_id: proc.session_id, chars: "", yield_time_ms: 500})
      }
      requireState(proc.session_id && proc.output.endsWith("Publishing key: "), "Publisher did not reach hidden input")
      await check(job, status)
      // Read this one secret only inside the live call, after the private terminal is ready.
      const cell = await read("get_spreadsheet_range", {
        sheet_name: host, range: "E" + job.row, value_render_option: "UNFORMATTED_VALUE"
      })
      const key = cell.values?.[0]?.[0]
      requireState(typeof key === "string" && /^[!-~]+$/.test(key), "Missing or invalid publishing key")
      sent = true
      proc = await tools.write_stdin({session_id: proc.session_id, chars: key + "\n", yield_time_ms: 1000})
      while (proc.session_id) proc = await tools.write_stdin({session_id: proc.session_id, chars: "", yield_time_ms: 10000})
      if (proc.exit_code === 3) return {rejected: true}
      requireState(proc.exit_code === 0, "Submission unconfirmed. Inspect post-started and the site. Do not retry")
      return await readJSON("api-result.json")
    } finally {
      if (!sent && proc.session_id) await tools.write_stdin({session_id: proc.session_id, chars: "\x03"})
    }
  }
  async function finish(job, run, result) {
    const status = claimText(run)
    if (result.state === "failed") {
      requireState((result.beforePost === true || result.rejected === true) && !result.url && typeof result.reason === "string"
        && /^[^\r\n]{1,100}$/.test(result.reason), "Failure requires a short non-secret reason for non-publication")
      return write(job, status, ["失败:" + result.reason])
    }
    requireState(["verified", "manual"].includes(result.state), "Invalid publication outcome")
    const passed = result.state === "verified"
    requireState(!passed || (result.http === true && result.rendered === true && result.url),
      "Both public checks must pass")
    requireState(!result.url || siteURL(result.url), "Unexpected public URL")
    const time = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 19).replace("T", " ")
    return write(job, status, result.url ? [passed ? "已发布" : "待人工检查", time, result.url] : ["待人工检查"])
  }
  return {next, claim, submit, finish}
})
