import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import {
    MAX_MOMENT_IMAGE_BYTES,
    buildMomentContextMenuSpec,
    formatComposeDraftPreview,
    normalizeMomentImageName,
    validateMomentImageFile,
} from './moments_logic.js'

const jsDir = path.dirname(fileURLToPath(import.meta.url))
const staticDir = path.resolve(jsDir, '..')
const zh = (z) => z
const en = (_z, e) => e

test('A4.2 validateMomentImageFile: accepts <= 4 MB PNG/JPEG/WebP/GIF including unnamed screenshots and uppercase MIME', () => {
    assert.equal(MAX_MOMENT_IMAGE_BYTES, 4 * 1024 * 1024)

    for (const [mime, name, expectedName] of [
        ['image/png', 'shot.png', 'shot.png'],
        ['image/jpeg', 'pic.jpg', 'pic.jpg'],
        ['image/webp', 'anim.webp', 'anim.webp'],
        ['image/gif', 'loop.gif', 'loop.gif'],
        ['IMAGE/PNG', '', 'moment.png'],
        ['IMAGE/JPEG', '', 'moment.jpg'],
        ['IMAGE/WEBP', '', 'moment.webp'],
        ['IMAGE/GIF', '', 'moment.gif'],
    ]) {
        const res = validateMomentImageFile({ type: mime, name, size: MAX_MOMENT_IMAGE_BYTES }, MAX_MOMENT_IMAGE_BYTES, { tt: zh })
        assert.equal(res.ok, true, `expected ${mime} (${name}) to pass`)
        assert.equal(res.name, expectedName)
        assert.equal(res.mime, mime.toLowerCase())
    }

    // Single-element FileList-like object also accepted
    const listLike = { length: 1, 0: { type: 'image/png', name: '', size: 1024 } }
    const singleRes = validateMomentImageFile(listLike, { tt: zh })
    assert.equal(singleRes.ok, true)
    assert.equal(singleRes.name, 'moment.png')
    assert.equal(normalizeMomentImageName({ type: 'image/png', name: '' }), 'moment.png')
})

test('A4.2 validateMomentImageFile: rejects > 4 MB, 0-byte, non-image/SVG/PDF, and multi-file inputs', () => {
    const tooBig = validateMomentImageFile({ type: 'image/png', name: 'big.png', size: MAX_MOMENT_IMAGE_BYTES + 1 }, MAX_MOMENT_IMAGE_BYTES, { tt: zh })
    assert.equal(tooBig.ok, false)
    assert.match(tooBig.error, /4 MB/)

    const tooBigEn = validateMomentImageFile({ type: 'image/png', name: 'big.png', size: MAX_MOMENT_IMAGE_BYTES + 1 }, MAX_MOMENT_IMAGE_BYTES, { tt: en })
    assert.equal(tooBigEn.ok, false)
    assert.match(tooBigEn.error, /4 MB/)

    const empty = validateMomentImageFile({ type: 'image/png', name: 'zero.png', size: 0 }, MAX_MOMENT_IMAGE_BYTES, { tt: zh })
    assert.equal(empty.ok, false)

    for (const bad of [
        { type: 'image/svg+xml', name: 'x.svg', size: 100 },
        { type: 'application/pdf', name: 'doc.pdf', size: 100 },
        { type: 'text/plain', name: 'note.txt', size: 100 },
        { type: '', name: 'note.txt', size: 100 },
        null,
    ]) {
        const res = validateMomentImageFile(bad, MAX_MOMENT_IMAGE_BYTES, { tt: zh })
        assert.equal(res.ok, false, `must reject ${JSON.stringify(bad)}`)
    }

    // Multi-file drop / pick must be rejected explicitly (max 1 image per moment)
    const multiArr = [
        { type: 'image/png', name: 'a.png', size: 100 },
        { type: 'image/png', name: 'b.png', size: 100 },
    ]
    const multiRes = validateMomentImageFile(multiArr, MAX_MOMENT_IMAGE_BYTES, { tt: zh })
    assert.equal(multiRes.ok, false)
    assert.match(multiRes.error, /1/)

    const multiListLike = { length: 2, 0: multiArr[0], 1: multiArr[1] }
    assert.equal(validateMomentImageFile(multiListLike, MAX_MOMENT_IMAGE_BYTES, { tt: zh }).ok, false)
    assert.equal(validateMomentImageFile([], MAX_MOMENT_IMAGE_BYTES, { tt: zh }).ok, false)
})

test('A4.2 formatComposeDraftPreview: empty prompt vs text/image/location draft summaries', () => {
    const empty = formatComposeDraftPreview({ prompt: '此刻想记点什么…', tt: zh })
    assert.deepEqual(empty, { text: '此刻想记点什么…', hasDraft: false })

    const textOnly = formatComposeDraftPreview({ text: '  今天  风很轻\n适合散步 ', tt: zh })
    assert.equal(textOnly.hasDraft, true)
    assert.equal(textOnly.text, '[草稿] 今天 风很轻 适合散步')

    const imgOnly = formatComposeDraftPreview({ hasImage: true, tt: zh })
    assert.equal(imgOnly.hasDraft, true)
    assert.equal(imgOnly.text, '[草稿] [图片]')

    const locOnly = formatComposeDraftPreview({ location: '上海 · 静安', tt: zh })
    assert.equal(locOnly.hasDraft, true)
    assert.equal(locOnly.text, '[草稿] · 上海 · 静安')

    const all = formatComposeDraftPreview({ text: '咖啡不错', hasImage: true, location: '上海 · 静安', tt: en })
    assert.equal(all.hasDraft, true)
    assert.equal(all.text, '[Draft] 咖啡不错 [Photo] · 上海 · 静安')
})

test('A4.2 buildMomentContextMenuSpec: full-surface menu routing for avatar, image, comment, and post', () => {
    // 1. Partner avatar (non-self + canDirect) vs self avatar
    const partnerAvatar = buildMomentContextMenuSpec({ surface: 'avatar', isMine: false, canDirect: true }, { tt: zh })
    assert.deepEqual(partnerAvatar.map(x => [x.id, x.label]), [
        ['view_timeline', '查看单人时间线'],
        ['open_direct', '去发私信'],
    ])

    const selfAvatar = buildMomentContextMenuSpec({ surface: 'avatar', isMine: true, canDirect: true }, { tt: zh })
    assert.deepEqual(selfAvatar.map(x => [x.id, x.label]), [
        ['view_timeline', '查看单人时间线'],
    ])

    const noDirectAvatar = buildMomentContextMenuSpec({ surface: 'avatar', isMine: false, canDirect: false }, { tt: en })
    assert.deepEqual(noDirectAvatar.map(x => [x.id, x.label]), [
        ['view_timeline', 'View timeline'],
    ])

    // 2. Moment image / sticker: exact 3 items
    const imgMenu = buildMomentContextMenuSpec({ surface: 'image' }, { tt: zh })
    assert.deepEqual(imgMenu.map(x => [x.id, x.label]), [
        ['view_image', '查看大图'],
        ['copy_image', '复制图片'],
        ['save_image', '另存为'],
    ])
    const imgMenuEn = buildMomentContextMenuSpec({ surface: 'image' }, { tt: en })
    assert.deepEqual(imgMenuEn.map(x => [x.id, x.label]), [
        ['view_image', 'View image'],
        ['copy_image', 'Copy image'],
        ['save_image', 'Save as'],
    ])

    // 3. Post body: selection takes precedence over full text; own post adds divider + danger delete; optional shared preview
    const postSelected = buildMomentContextMenuSpec({
        surface: 'post',
        text: '一整段动态正文',
        selectedText: '动态正文',
        isMine: true,
        hasSharedPreview: true,
    }, { tt: zh })
    assert.equal(postSelected[0].id, 'copy_text')
    assert.equal(postSelected[0].label, '复制选中')
    assert.equal(postSelected[0].copyText, '动态正文')
    assert.equal(postSelected[1].id, 'reply')
    assert.equal(postSelected[2].id, 'preview_shared')
    assert.equal(postSelected[3], '-')
    assert.deepEqual(
        { id: postSelected[4].id, label: postSelected[4].label, danger: postSelected[4].danger },
        { id: 'delete', label: '删除', danger: true },
    )

    const otherPost = buildMomentContextMenuSpec({
        surface: 'post',
        text: '他人的动态',
        selectedText: '',
        isMine: false,
        hasSharedPreview: false,
    }, { tt: zh })
    assert.deepEqual(otherPost.map(x => [x.id, x.label]), [
        ['copy_text', '复制文字'],
        ['reply', '回复'],
    ])

    // Image-only post without text omits copy_text
    const imageOnlyPost = buildMomentContextMenuSpec({
        surface: 'post',
        text: '',
        selectedText: '',
        isMine: false,
    }, { tt: zh })
    assert.deepEqual(imageOnlyPost.map(x => x.id), ['reply'])

    // 4. Comment: selection priority + own delete vs other no delete, never shared preview
    const ownComment = buildMomentContextMenuSpec({
        surface: 'comment',
        text: '早安',
        selectedText: '',
        isMine: true,
        hasSharedPreview: true,
    }, { tt: zh })
    assert.deepEqual(ownComment.map(x => (x === '-' ? '-' : x.id)), ['copy_text', 'reply', '-', 'delete'])
    assert.equal(ownComment[0].label, '复制文字')
    assert.equal(ownComment[3].danger, true)

    const otherCommentSelected = buildMomentContextMenuSpec({
        surface: 'comment',
        text: '阿青的评论内容',
        selectedText: '评论内容',
        isMine: false,
    }, { tt: zh })
    assert.deepEqual(otherCommentSelected.map(x => [x.id, x.label]), [
        ['copy_text', '复制选中'],
        ['reply', '回复'],
    ])
})

test('A4.2 static guards: no legacy rotate patch or 750KB canvas compression, 4MB direct upload, sticker lightbox, contextmenu input/textarea passthrough, zero-border reply well', () => {
    const momentsSrc = fs.readFileSync(path.join(jsDir, 'moments.js'), 'utf8')
    const momentsCss = fs.readFileSync(path.join(staticDir, 'moments.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '')

    // Removed legacy hacks
    assert.equal(momentsSrc.includes('img.style.rotate'), false, 'must not patch a duplicate 3rd rotate button on the shared lightbox')
    assert.equal(momentsSrc.includes('MAX_PICTURE'), false, 'must not use legacy 750 KB base64 compression')
    assert.equal(momentsSrc.includes('function fitted('), false, 'must remove legacy canvas white-fill fitted()')

    // 4 MB direct upload + ObjectURL lifecycle + clipboard items + location field + Ctrl+Enter
    assert.match(momentsSrc, /momentsApi\.uploadMedia\(/)
    assert.match(momentsSrc, /URL\.createObjectURL\(/)
    assert.match(momentsSrc, /URL\.revokeObjectURL\(/)
    assert.match(momentsSrc, /getAsFile/)
    assert.match(momentsSrc, /class="mom-location"[^>]*maxlength="200"/)
    assert.match(momentsSrc, /maxlength="4000"/)
    assert.match(momentsSrc, /\[input,\s*locationInput,/)
    assert.match(momentsSrc, /e\.key === 'Enter' && \(e\.ctrlKey \|\| e\.metaKey\)/)

    // Left-click opens lightbox for both .mom-image and .mom-sticker, while wide-image detection stays .mom-image only
    assert.match(momentsSrc, /if \(hit\.matches\('\.mom-image, \.mom-sticker'\)\) preview\(post\)/)
    assert.match(momentsSrc, /if \(!img\.closest\?\.\('\.mom-image'\)/)

    // Context menu lets input & textarea bubble to unified contextmenu.js and routes all 4 surfaces
    assert.match(momentsSrc, /if \(target\.closest\('input, textarea'\)\) return/)
    assert.match(momentsSrc, /\.mom-unread-strip \[data-writer\]/)
    assert.match(momentsSrc, /\.mom-post > \.mom-avatar/)
    assert.match(momentsSrc, /target\.closest\('\.mom-image, \.mom-sticker'\)/)
    assert.match(momentsSrc, /buildMomentContextMenuSpec\(/)

    // Reply well renders zero avatars and startReply removes any existing .mom-reply before mounting the single focused input
    const replyWellRender = momentsSrc.match(/const lines = comments\.map[\s\S]*?\.join\(''\)/)?.[0] || ''
    assert.ok(replyWellRender.length > 0)
    assert.equal(replyWellRender.includes('avatar('), false, 'reply well must never render avatars')
    assert.equal(replyWellRender.includes('<img'), false, 'reply well must never render <img>')
    assert.match(momentsSrc, /querySelectorAll\('\.mom-reply'\)/)

    // CSS contracts: border-left-width: 0 on .mom-reply-well, box-sizing & width on .mom-location, sticker & dropping states, zero hex colors
    assert.match(momentsCss, /\.mom-reply-well\s*\{[^}]*border:\s*0;[^}]*border-left-width:\s*0;/)
    assert.match(momentsCss, /\.mom-location\s*\{[^}]*box-sizing:\s*border-box;[^}]*width:\s*100%;/)
    assert.match(momentsCss, /\.mom-compose\.is-dropping\s*\{/)
    assert.match(momentsCss, /\.mom-prompt\.has-draft\s*\{/)
    assert.match(momentsCss, /\.mom-sticker\s*\{[^}]*max-width:\s*120px;[^}]*max-height:\s*120px;/)
    const hexMatches = momentsCss.match(/#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/g) || []
    assert.deepEqual(hexMatches, [])
})
