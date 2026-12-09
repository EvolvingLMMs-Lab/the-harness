import assert from 'node:assert/strict'
import test from 'node:test'
import { renderMarkdown, markdown } from '../packages/app/ui/static/js/markdown.js'

test('PDF references use local actions without enabling file or unsafe hrefs', () => {
    const html = renderMarkdown('`report.pdf` [local](file:///tmp/report%20v2.pdf) [win](C:/docs/report.pdf)'
        + ' [win URI](file:///C:/docs/report.pdf)'
        + ' [absolute](/tmp/report.pdf) [network](file://server/report.pdf) [unc](//server/report.pdf)'
        + ' [unsafe](javascript:report.pdf) [external](https://example.com/report.pdf)'
        + ' [encoded UNC](/%2fserver/report.pdf) [encoded NUL](file:///tmp/bad%00.pdf)')
    assert.match(html, /data-act="open-file" data-arg="report\.pdf"/)
    for (const path of ['file:///tmp/report%20v2.pdf', 'C:/docs/report.pdf', 'file:///C:/docs/report.pdf', '/tmp/report.pdf']) {
        assert.ok(html.includes(`data-act="open-local-path" data-arg="${path}"`))
    }
    assert.equal((html.match(/data-act="open-local-path"/g) || []).length, 4)
    assert.doesNotMatch(html, /href="(?:file:|javascript:|\/)/i)
    assert.match(html, /href="https:\/\/example\.com\/report\.pdf"/)
})

test('renders inline and display LaTeX with subscripts, row breaks, and operators', () => {
    assert.equal(markdown, renderMarkdown)
    const inlineHtml = renderMarkdown('Weight is $w_{i,j}$ and \\(a \\ge b\\).')
    assert.match(inlineHtml, /class="katex"/)
    assert.doesNotMatch(inlineHtml, /<em>/)
    assert.match(inlineHtml, /class="math-inline"/)

    const blockHtml = renderMarkdown('Matrix:\n\n$$\\begin{pmatrix} a \\\\ b \\end{pmatrix} \\ge 0$$\n\nAlso:\n\n\\[w_{i,j} = 1\\]')
    assert.match(blockHtml, /class="math-block"/)
    assert.match(blockHtml, /class="katex-display"/)
    assert.match(blockHtml, /class="katex"/)
})

test('does not double-escape angle brackets or ampersands in Marked v18 inline codespans', () => {
    const html = renderMarkdown('Compare `a < b && c > d` and `x === "y"` carefully.')
    assert.match(html, /<code>a &lt; b &amp;&amp; c &gt; d<\/code>/)
    assert.doesNotMatch(html, /&amp;lt;|&amp;gt;|&amp;amp;/)
    assert.match(html, /<code>x === &quot;y&quot;<\/code>/)
})

test('leaves $ inside inline and fenced code untouched and adds code header + copy button', () => {
    const html = renderMarkdown("Inline `$w_{i,j}$` and block:\n\n```python\nprice = '$1.50'\nmath = '$x + y$'\n```")
    assert.doesNotMatch(html, /class="katex"/)
    assert.match(html, /\$w_\{i,j\}\$/)
    assert.match(html, /class="cb"/)
    assert.match(html, /class="cb-lang">python</)
    assert.match(html, /data-act="copy-code"/)
})

test('enforces left and right $ boundaries so currency, env vars, and mid-word $ stay literal', () => {
    const html = renderMarkdown('Apples cost $1.50 and pears cost $0.50. Check $PATH, foo$x$, price$1$, and var$2$.')
    assert.doesNotMatch(html, /class="katex"/)
    assert.match(html, /\$1\.50/)
    assert.match(html, /\$0\.50/)
    assert.match(html, /\$PATH/)
    assert.match(html, /foo\$x\$/)
    assert.match(html, /price\$1\$/)
})

test('preserves blockquote and list structure around display math', () => {
    const bq = renderMarkdown('> Note before:\n> $$E = mc^2$$\n> still inside quote')
    assert.match(bq, /<blockquote>[\s\S]*class="math-block"[\s\S]*still inside quote[\s\S]*<\/blockquote>/)

    const list = renderMarkdown('- First item:\n  $$a^2 + b^2 = c^2$$\n- Second item')
    assert.match(list, /<ul>[\s\S]*<li>[\s\S]*class="math-block"[\s\S]*<\/li>[\s\S]*<li>Second item<\/li>[\s\S]*<\/ul>/)
})

test('uses per-call random math placeholder nonces so literal prose cannot collide', () => {
    const html = renderMarkdown('Literal HARNESSMATHBLOCK0END and $x + 1$ stay distinct.')
    assert.match(html, /HARNESSMATHBLOCK0END/)
    assert.match(html, /class="math-inline"/)
})

test('handles unclosed streaming $ and $$ safely without crashing', () => {
    const html1 = renderMarkdown('Streaming inline $x + y')
    assert.doesNotMatch(html1, /class="katex"/)
    assert.match(html1, /\$x \+ y/)

    const html2 = renderMarkdown('Streaming block $$a + b')
    assert.doesNotMatch(html2, /class="katex"/)
    assert.match(html2, /\$\$a \+ b/)
})

test('strips XSS payloads and enforces KaTeX trust: false', () => {
    const html = renderMarkdown(
        'Hello <script>alert(1)</script><img src="x" onerror="alert(2)"> '
        + '[bad](javascript:alert(3)) and $\\href{javascript:alert(4)}{click}$'
    )
    assert.doesNotMatch(html, /<script/i)
    assert.doesNotMatch(html, /onerror/i)
    assert.doesNotMatch(html, /href\s*=\s*["']?javascript:/i)
    assert.doesNotMatch(html, /<a[^>]+javascript:/i)
    assert.match(html, /#cc0000/i)
})

test('wraps wide Markdown tables in horizontally scrollable .tbl container', () => {
    const html = renderMarkdown('| A | B | C |\n|---|---|---|\n| 1 | 2 | 3 |')
    assert.match(html, /<div class="tbl"><table>/)
})

test('does not let $ across GFM table cells break table headers or body rows', () => {
    const reportTable = [
        '| Arm | Pass (20/20 有效) | BT $/Pass | OR Total$ | Cache% | AvgTurns | SysChr | BT Fired |',
        '|---|---:|---:|---:|---:|---:|---:|---:|',
        '| **B0@t0** | 7/20 (35.0%) | $0.1316 | $0.3381 | 86.9% | 17.2 | 912 | 0 |',
        '| **B4@t15_unreverted**（未回滚合并） | **7/20 (35.0%)** | $0.1448 | $0.3358 | **91.6%** | 17.4 | **1,909** | 1 |',
    ].join('\n')
    const html = renderMarkdown(reportTable)
    assert.match(html, /<div class="tbl"><table>/)
    assert.equal((html.match(/<th\b/g) || []).length, 8)
    assert.match(html, /<th[^>]*>BT \$\/Pass<\/th>/)
    assert.match(html, /<th[^>]*>OR Total\$<\/th>/)
    assert.match(html, /<td[^>]*>\$0\.1316<\/td>/)
    assert.match(html, /<td[^>]*>\$0\.3381<\/td>/)
    assert.doesNotMatch(html, /class="katex"/)

    const bodyPairs = [
        '| Item | Low | High |',
        '|---|---:|---:|',
        '| Cost | $10 | 20$ |',
        '| Rate | BT $/Pass | OR Total$ |',
    ].join('\n')
    const bodyHtml = renderMarkdown(bodyPairs)
    assert.match(bodyHtml, /<div class="tbl"><table>/)
    assert.equal((bodyHtml.match(/<th\b/g) || []).length, 3)
    assert.match(bodyHtml, /<td[^>]*>\$10<\/td>/)
    assert.match(bodyHtml, /<td[^>]*>20\$<\/td>/)
    assert.match(bodyHtml, /<td[^>]*>BT \$\/Pass<\/td>/)
    assert.match(bodyHtml, /<td[^>]*>OR Total\$<\/td>/)
    assert.doesNotMatch(bodyHtml, /class="katex"/)
})

test('does not let unclosed \\( and \\) across table cells break table structure', () => {
    const tbl = '| Left | Right |\n|---|---|\n| left \\(a | b\\) right |'
    const html = renderMarkdown(tbl)
    assert.match(html, /<div class="tbl"><table>/)
    assert.equal((html.match(/<th\b/g) || []).length, 2)
    assert.equal((html.match(/<td\b/g) || []).length, 2)
    assert.doesNotMatch(html, /class="katex"/)
})

test('renders valid inline KaTeX math inside individual GFM table cells', () => {
    const tbl = '| Formula | Value | Cost |\n|---|---|---:|\n| $w_{i,j}$ | \\(a \\ge b\\) | $1.50 |\n| $\\|x\\| \\ge 0$ | $x + 1$ | $0.50 |'
    const html = renderMarkdown(tbl)
    assert.match(html, /<div class="tbl"><table>/)
    assert.equal((html.match(/<th\b/g) || []).length, 3)
    assert.equal((html.match(/<td\b/g) || []).length, 6)
    assert.equal((html.match(/class="math-inline"/g) || []).length, 4)
    assert.equal((html.match(/class="katex"/g) || []).length, 4)
    assert.match(html, /<td[^>]*>\$1\.50<\/td>/)
    assert.match(html, /<td[^>]*>\$0\.50<\/td>/)
    assert.doesNotMatch(html, /<em>/)
})

test('handles escaped \\$ and \\\\$x$ boundaries, unclosed $$+$, and masks emphasis inside math', () => {
    const escaped = renderMarkdown('Cost is \\$10 and \\$20, not \\$x$.')
    assert.doesNotMatch(escaped, /class="katex"/)
    assert.match(escaped, /\$10/)
    assert.match(escaped, /\$20/)
    assert.match(escaped, /\$x\$/)

    const backslashBeforeMath = renderMarkdown('Backslash before math: \\\\$x + 1$.')
    assert.match(backslashBeforeMath, /\\<span class="math-inline">/)
    assert.match(backslashBeforeMath, /class="katex"/)

    const emBeforeMath = renderMarkdown('Compute 2 * 3 = 6 and $a * b$, plus _note and $w_{i,j}$.')
    assert.doesNotMatch(emBeforeMath, /<em>/)
    assert.equal((emBeforeMath.match(/class="math-inline"/g) || []).length, 2)

    const unclosedMix = renderMarkdown('Unclosed $$a + b$')
    assert.doesNotMatch(unclosedMix, /class="katex"/)
    assert.match(unclosedMix, /\$\$a \+ b\$/)

    const tripleDollar = renderMarkdown('Triple $$$x$')
    assert.doesNotMatch(tripleDollar, /class="katex"/)
    assert.match(tripleDollar, /\$\$\$x\$/)

    const multiBq = renderMarkdown('> Intro:\n> $$\n> a + b = c\n> $$\n> Outro')
    assert.match(multiBq, /<blockquote>[\s\S]*class="math-block"[\s\S]*Outro[\s\S]*<\/blockquote>/)

    const customKatex = renderMarkdown('Value $x$', { katex: { renderToString: (t) => `<span class="custom-tex">${t}</span>` } })
    assert.match(customKatex, /<span class="math-inline"><span class="custom-tex">x<\/span><\/span>/)
})

test('wires relative, file://, and line-anchored Markdown links and codespans safely', () => {
    const html = renderMarkdown(
        '[AGENTS](../AGENTS.md) '
        + '[cover](building-autonomous-agents/pieces/cover/cover.js) '
        + '[host](file:///C:/repo/packages/app/host.py#L505-L520) '
        + '[unix](/repo/src/app.py:18) '
        + '`src/app.py:42` `./out/demo.mp4` `packages\\app\\host.py#L99` '
        + '[bad-scheme](vbscript:msgbox) [anchor](#section-1)'
    )
    assert.match(html, /data-act="open-file" data-arg="\.\.\/AGENTS\.md"/)
    assert.match(html, /data-act="open-file" data-arg="building-autonomous-agents\/pieces\/cover\/cover\.js"/)
    assert.match(html, /data-act="open-file" data-arg="C:\/repo\/packages\/app\/host\.py" data-line="505"/)
    assert.match(html, /data-act="open-file" data-arg="\/repo\/src\/app\.py" data-line="18"/)
    assert.match(html, /data-act="open-file" data-arg="src\/app\.py" data-line="42"/)
    assert.match(html, /data-act="open-file" data-arg="\.\/out\/demo\.mp4"/)
    assert.match(html, /data-act="open-file" data-arg="packages\/app\/host\.py" data-line="99"/)
    assert.doesNotMatch(html, /vbscript:/i)
    assert.doesNotMatch(html, /data-arg="#section-1"/)
})

test('renders local Markdown images and videos safely with deferred or direct media resolution', () => {
    const chatHtml = renderMarkdown('![arch](docs/arch.png) ![demo](out/demo.mp4) ![bad](javascript:alert(1))')
    assert.match(chatHtml, /<img class="md-img" data-local-media="docs\/arch\.png" alt="arch"/)
    assert.match(chatHtml, /<video class="md-vid" data-local-media="out\/demo\.mp4" controls preload="metadata" playsinline><\/video>/)
    assert.doesNotMatch(chatHtml, /javascript:/i)

    const resolvedHtml = renderMarkdown('![arch](./arch.png) ![demo](./demo.mp4)', {
        resolveMediaSrc: (p) => `/api/app/place_file?path=${encodeURIComponent(p)}&raw=1`,
    })
    assert.match(resolvedHtml, /<img class="md-img" src="\/api\/app\/place_file\?path=\.%2Farch\.png&amp;raw=1"/)
    assert.match(resolvedHtml, /<video class="md-vid" src="\/api\/app\/place_file\?path=\.%2Fdemo\.mp4&amp;raw=1" controls preload="metadata" playsinline><\/video>/)
})
