// All connectors, commands, files used by the workflow, and terminal input are simulated.
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const filename = path.join(__dirname, '../scripts/yiant_sheet.js')
const openYiant = vm.runInThisContext(fs.readFileSync(filename, 'utf8'), {filename})
const host = 'www.yianttech.com'
const config = {
  host, id: 'test-sheet', gid: 0,
  headers: ['核心关键字','目标国家','目标客户','相关产品链接','发布密钥','发布状态','发布时间','新发布文章链接']
}
const source = ['Nickel strip', 'Market A', 'Procurement', 'https://' + host + '/product.html']
const run = 'test_123'
const owner = '处理中:' + run
const url = 'https://' + host + '/article.html'
const verified = {state: 'verified', url, http: true, rendered: true}
const rowDir = '/temporary test/' + run + '/row-2'
const mockKey = 'fixture-value-only'
const response = structuredContent => ({structuredContent})
const printed = data => ({exit_code: 0, output: JSON.stringify(data)})

function fixture() {
  const properties = {sheetId: 0, title: host, sheetType: 'GRID',
    gridProperties: {rowCount: 10, columnCount: 8}}
  const f = {
    metadata: {spreadsheetId: config.id, sheets: [{properties}]},
    properties, headings: [...config.headers],
    inputs: {2: [...source]}, states: {}, key: mockKey,
    ranges: [], writes: [], events: [], commands: [], stdin: [],
    files: {
      'validation.json': {valid: true, upload: {
        site_host: host, seed: [run, host, 2, source[0]].join('|'),
        target_country: source[1], target_customer: source[2]}},
      'product-discovery.json': {run_id: run, site_host: host, seed_urls: [source[3]]},
      'api-result.json': {article_url: url, article_id: 12}
    }
  }
  const tools = {
    async exec_command(args) {
      f.commands.push(args)
      if (args.cmd === 'python3 scripts/yiant_config.py') return printed(config)
      if (args.cmd.startsWith('cat ') || args.cmd.startsWith('python3 scripts/yiant_config.py --discovery ')) {
        const data = f.files[path.basename(args.cmd)]
        return data ? printed(data) : {exit_code: 1, output: ''}
      }
      assert.match(args.cmd, /^exec python3 scripts\/publish_article\.py /)
      assert.equal(args.tty, true)
      f.events.push('publisher')
      f.onPublisher?.()
      return {session_id: 1, output: ''}
    },
    async write_stdin({session_id, chars}) {
      assert.equal(session_id, 1)
      if (chars === '') {
        if (f.stdin.length) return {exit_code: f.processExit ?? 0, output: 'end'}
        f.events.push('prompt')
        return {session_id, output: f.prompt ?? 'Publishing key: '}
      }
      f.stdin.push(chars)
      return chars === '\x03' ? {exit_code: 130} : {session_id, output: 'submitting'}
    }
  }
  function fake(name, handler) {
    tools['mcp__codex_apps__google_drive_' + name] = async args => {
      assert.equal(args.spreadsheet_id, config.id)
      return response(handler(args))
    }
  }
  fake('get_spreadsheet_metadata', () => f.metadata)
  fake('get_spreadsheet_range', ({sheet_name, range, value_render_option}) => {
    assert.equal(sheet_name, host)
    if (range === 'A1:H1') return {values: [f.headings]}
    assert.equal(range, 'E2')
    assert.equal(value_render_option, 'UNFORMATTED_VALUE')
    f.events.push('read-key')
    return {values: [[f.key]]}
  })
  fake('get_spreadsheet_ranges', ({ranges}) => {
    f.ranges.push(ranges.map(r => r.range))
    const valueRanges = ranges.map(({sheet_name, range}) => {
      assert.equal(sheet_name, host)
      const [, first, start, last, end] = /^([AF])(\d+):([DH])(\d+)$/.exec(range)
      assert.equal(first === 'A' ? 'D' : 'H', last)
      const data = first === 'A' ? f.inputs : f.states
      const values = []
      for (let n = Number(start); n <= Number(end); n++) values.push(data[n] ?? [])
      while (values.length && !values.at(-1).length) values.pop()
      return {values}
    })
    return {valueRanges}
  })
  fake('get_spreadsheet_cells', ({ranges}) => {
    assert.deepEqual(ranges, ["'" + host + "'!F2:H2"])
    const values = (f.states[2] || []).map(stringValue => ({userEnteredValue: {stringValue}}))
    const grid = {startRow: 1, startColumn: 5, rowData: [{values}]}
    f.modifyGrid?.(grid)
    f.events.push('check')
    return {spreadsheetId: config.id, sheets: [{properties, data: [grid]}]}
  })
  fake('batch_update_spreadsheet', ({requests}) => {
    f.writes.push(requests)
    const update = requests[0].updateCells
    const row = update.range.startRowIndex + 1
    f.states[row] = update.rows[0].values.map(c => c.userEnteredValue.stringValue)
    f.afterWrite?.()
    return {}
  })
  f.open = live => openYiant(tools, '/mock/skill', live)
  return f
}

async function claimed(f) {
  const api = await f.open(true)
  const job = await api.next()
  await api.claim(job, run)
  return {job, api}
}

test('default and non-boolean modes only read A:D and F:H, skip empty and occupied rows', async () => {
  const f = fixture()
  for (const [i, state] of ['已发布','待人工检查','失败:暂停','处理中:other'].entries()) {
    f.inputs[i + 2] = source
    f.states[i + 2] = [state]
  }
  f.inputs[7] = source
  f.inputs[8] = source
  for (const mode of [undefined, false, 'true']) {
    const api = await f.open(mode)
    assert.deepEqual(Object.keys(api), ['next'])
    assert.deepEqual(await api.next(), {
      row: 7, keyword: source[0], country: source[1], customer: source[2], product: source[3]
    })
  }
  assert.deepEqual(f.events, [])
  assert.deepEqual(f.writes, [])
})

test('sparse second batch preserves sheet coordinates and stops at grid end', async () => {
  const f = fixture()
  f.properties.gridProperties.rowCount = 106
  f.states[2] = ['已发布']
  f.inputs[106] = source
  const api = await f.open()
  assert.equal((await api.next()).row, 106)
  assert.deepEqual(f.ranges, [['A2:D101','F2:H101'], ['A102:D106','F102:H106']])
  f.states[106] = [owner]
  assert.equal(await api.next(), null)
})

test('wrong workbook, hidden or renamed tab, wrong gid, missing column or bad header stop before scan', async () => {
  for (const change of [
    f => { f.metadata.spreadsheetId = 'other' },
    f => { f.properties.hidden = true },
    f => { f.properties.title = 'example.org' },
    f => { f.properties.sheetId = 8 },
    f => { f.properties.gridProperties.columnCount = 7 },
    f => { f.headings.reverse() }
  ]) {
    const f = fixture()
    change(f)
    await assert.rejects((await f.open()).next(), /mismatch|headers/)
    assert.deepEqual(f.ranges, [])
  }
})

test('prior evidence, incomplete data and other hosts block the first pending row', async () => {
  for (const change of [
    f => { f.states[2] = ['', '', url] },
    f => { f.inputs[2][2] = '' },
    f => { f.inputs[2][3] = 'https://' + host + '.example.org/product' }
  ]) {
    const f = fixture()
    f.inputs[3] = source
    change(f)
    await assert.rejects((await f.open()).next(), /row 2/)
  }
})

test('claim changes only F, verified result changes only F:H with Shanghai time', async t => {
  const f = fixture()
  const {job, api} = await claimed(f)
  assert.deepEqual(f.states[2], [owner])
  t.mock.method(Date, 'now', () => Date.parse('2026-01-01T18:02:03Z'))
  await api.finish(job, run, verified)
  assert.deepEqual(f.states[2], ['已发布', '2026-01-02 02:02:03', url])
  assert.equal(f.writes.length, 2)
  for (const [i, output] of [[0, [owner]], [1, f.states[2]]]) {
    assert.deepEqual(f.writes[i], [{updateCells: {
      range: {sheetId: 0, startRowIndex: 1, endRowIndex: 2,
        startColumnIndex: 5, endColumnIndex: 5 + output.length},
      rows: [{values: output.map(stringValue => ({userEnteredValue: {stringValue}}))}],
      fields: 'userEnteredValue'
    }}])
  }
})

test('do not overwrite changed selection, formula, validation rule or wrong grid coordinates', async () => {
  for (const change of [
    f => { f.states[2] = ['处理中:other'] },
    f => { f.inputs[2][0] = 'New keyword' },
    f => { f.modifyGrid = g => { g.startColumn = 4 } },
    f => { f.modifyGrid = g => g.rowData[0].values.push({userEnteredValue: {formulaValue: '=""'}}) },
    f => { f.modifyGrid = g => g.rowData[0].values.push({dataValidation: {strict: true}}) }
  ]) {
    const f = fixture()
    const api = await f.open(true)
    const job = await api.next()
    change(f)
    await assert.rejects(api.claim(job, run), /changed|coordinates|validation/)
    assert.deepEqual(f.writes, [])
  }
})

test('reconcile lost write response without retry and reject conflicting readback', async () => {
  for (const conflict of [false, true]) {
    const f = fixture()
    f.afterWrite = () => {
      if (conflict) f.states[2] = ['处理中:other']
      throw new Error('lost response')
    }
    if (conflict) await assert.rejects(claimed(f), /Unconfirmed write/)
    else await claimed(f)
    assert.equal(f.writes.length, 1)
  }
})

test('submission requires bound validation, product discovery, row directory and current claim', async () => {
  for (const change of [
    f => { f.files['validation.json'].valid = false },
    f => { f.files['validation.json'].upload.seed = 'different job' },
    f => { f.files['validation.json'].upload.target_country = 'other' },
    f => { f.files['product-discovery.json'].seed_urls = [] },
    f => { f.states[2] = ['处理中:other'] }
  ]) {
    const f = fixture()
    const {job, api} = await claimed(f)
    change(f)
    await assert.rejects(api.submit(job, run, rowDir), /different job|ownership changed/)
    await assert.rejects(api.submit(job, run, rowDir + '3'), /directory/)
    assert.ok(!f.events.includes('publisher'))
    assert.ok(!f.events.includes('read-key'))
  }
})

test('only the confirmed hidden terminal receives the single-row test key', async () => {
  const f = fixture()
  const {job, api} = await claimed(f)
  const result = await api.submit(job, run, rowDir)
  assert.deepEqual(result, f.files['api-result.json'])
  assert.deepEqual(f.events, ['check', 'check', 'publisher', 'prompt', 'check', 'read-key'])
  assert.deepEqual(f.stdin, [mockKey + '\n'])
  assert.match(f.commands.find(c => c.tty).cmd, /--sheet-key --validated-dir '/)
  assert.ok(!JSON.stringify([f.commands, result, f.writes]).includes(mockKey))
})

test('prompt failure, late ownership loss or invalid key aborts before submission', async () => {
  for (const change of [
    f => { f.prompt = 'not ready' },
    f => { f.onPublisher = () => { f.states[2] = ['处理中:other'] } },
    f => { f.key = 'invalid\ninput' }
  ]) {
    const f = fixture()
    const {job, api} = await claimed(f)
    change(f)
    await assert.rejects(api.submit(job, run, rowDir), /hidden input|ownership changed|invalid publishing key/)
    assert.deepEqual(f.stdin, ['\x03'])
    if (f.key === mockKey) assert.ok(!f.events.includes('read-key'))
    assert.equal(f.writes.length, 1)
  }
})

test('uncertain submission never replays terminal input or updates the Sheet', async () => {
  const f = fixture()
  const {job, api} = await claimed(f)
  f.processExit = 1
  await assert.rejects(api.submit(job, run, rowDir), /Do not retry/)
  assert.deepEqual(f.stdin, [mockKey + '\n'])
  assert.equal(f.writes.length, 1)
})

test('a definite rejection allows a concise failure without a speculative retry', async () => {
  const f = fixture()
  const {job, api} = await claimed(f)
  f.processExit = 3
  const rejected = await api.submit(job, run, rowDir)
  assert.deepEqual(rejected, {rejected: true})
  assert.deepEqual(f.stdin, [mockKey + '\n'])
  await api.finish(job, run, {state: 'failed', reason: '请求被拒绝', ...rejected})
  assert.deepEqual(f.states[2], ['失败:请求被拒绝'])
})

test('verification needs both checks and a same-site URL, and never overwrites a lost claim', async () => {
  const f = fixture()
  const {job, api} = await claimed(f)
  for (const result of [
    {...verified, http: false}, {...verified, rendered: false}, {...verified, url: ''},
    {...verified, url: 'https://example.org/'}, {state: 'failed', reason: 'Timeout'}
  ]) await assert.rejects(api.finish(job, run, result), /public checks|URL|Failure requires/)
  f.states[2] = ['处理中:other']
  await assert.rejects(api.finish(job, run, verified), /ownership changed/)
  assert.equal(f.writes.length, 1)
})

test('failure and manual review retain only known publication evidence', async () => {
  for (const result of [
    {state: 'manual'}, {state: 'manual', url},
    {state: 'failed', beforePost: true, reason: '资料不足'}
  ]) {
    const f = fixture()
    const {job, api} = await claimed(f)
    await api.finish(job, run, result)
    const expected = result.state === 'failed' ? '失败:资料不足' : '待人工检查'
    if (result.url) {
      assert.equal(f.states[2][0], expected)
      assert.ok(f.states[2][1])
      assert.equal(f.states[2][2], url)
    } else assert.deepEqual(f.states[2], [expected])
  }
})
