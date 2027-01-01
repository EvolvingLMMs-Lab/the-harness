// Shared Owner Profile editor & modal (SSOT across Rail menu, Settings › My Profile, and Onboarding).
import { esc, tt } from './i18n.js'
import { me as fetchMe, updateMe, uploadMeAvatar, deleteMeAvatar } from './api.js'
import { dialog, closeDialog, toast, said } from './ui.js'

const MAX_OWNER_AVATAR_BYTES = 8 * 1024 * 1024
const ALLOWED_MIME = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/gif'])

function safeAvatarUrl(raw) {
    if (typeof raw !== 'string') return ''
    const t = raw.trim()
    if (!t) return ''
    if (t.startsWith('/') || t.startsWith('http://') || t.startsWith('https://') || t.startsWith('data:image/')) return t
    return ''
}

export function ownerDisplayName(profile, fallback = '') {
    const name = String(profile?.display_name || fallback || profile?.participant_id || '').trim()
    return name || tt('我', 'Me')
}

export function ownerInitial(name) {
    return [...(String(name || '').trim() || tt('我', 'Me'))][0]
}

export function applyMeProfile(app, profile) {
    if (!app || !profile || typeof profile !== 'object') return
    app.me = { ...(app.me || {}), ...profile }
    app.ownerProfile = {
        ...(app.ownerProfile || {}),
        owner_name: app.me.display_name || app.ownerProfile?.owner_name || '',
        bio: typeof app.me.bio === 'string' ? app.me.bio : (app.ownerProfile?.bio || ''),
    }
    app.shell?.refreshMe?.()
    app.refreshShell?.({ all: true })
}

export function renderOwnerProfileFieldsHtml(profile = {}, {
    showSave = true,
    compact = false,
} = {}) {
    const name = String(profile?.display_name || '').trim()
    const bio = String(profile?.bio || '')
    const avatarUrl = safeAvatarUrl(profile?.avatar?.url)
    const initial = ownerInitial(name || tt('我', 'Me'))
    const avatarContent = avatarUrl
        ? `<img src="${esc(avatarUrl)}" alt="${esc(name || tt('我', 'Me'))}">`
        : `<span>${esc(initial)}</span>`
    return `<div class="owner-prof${compact ? ' is-compact' : ''}" data-owner-prof>
  <div class="sr" data-owner-avatar-row>
    <div>
      <b id="owner-av-lbl">${tt('头像', 'Avatar')}</b>
      <small>${tt('显示在左上角、消息、群聊与动态中（支持 PNG / JPG / WebP，最大 8 MB）。', 'Shown in the sidebar, messages, groups, and Moments (PNG/JPG/WebP, up to 8 MB).')}</small>
    </div>
    <div class="ctl owner-prof-av-ctl">
      <div class="owner-prof-av" data-owner-av-preview>${avatarContent}</div>
      <div class="owner-prof-av-btns">
        <button type="button" class="btn quiet" data-owner-av-upload>${tt('上传头像', 'Upload avatar')}</button>
        <button type="button" class="btn quiet" data-owner-av-clear${avatarUrl ? '' : ' hidden'}>${tt('恢复默认', 'Reset')}</button>
      </div>
      <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" data-owner-av-file hidden>
    </div>
  </div>
  <div class="sr" data-owner-name-row>
    <div>
      <b id="owner-name-lbl">${tt('怎么称呼你', 'Your name')}</b>
      <small>${tt('所有伙伴和消息列表都会使用这个称呼。', 'Used across messages, Moments, and by all partners.')}</small>
    </div>
    <div class="ctl">
      <input type="text" class="field" maxlength="80" aria-labelledby="owner-name-lbl" data-owner-name value="${esc(name)}" placeholder="${esc(tt('例如：Alex、林深', 'e.g. Alex'))}">
    </div>
  </div>
  <div class="sr long" data-owner-bio-row>
    <div>
      <b id="owner-bio-lbl">${tt('关于你', 'About you')}</b>
      <small>${tt('全局主人简介，所有伙伴默认可见，不再绑在单个伙伴身上。', 'Shared owner bio visible to all partners by default.')}</small>
    </div>
    <div class="ctl">
      <textarea class="field" rows="4" maxlength="2000" aria-labelledby="owner-bio-lbl" data-owner-bio placeholder="${esc(tt('介绍一下你的背景、偏好或工作习惯（选填）…', 'Share your background, preferences, or working style (optional)…'))}">${esc(bio)}</textarea>
    </div>
  </div>
  ${showSave ? `<div class="owner-prof-foot">
    <span class="owner-prof-status" role="status" data-owner-status></span>
    <button type="button" class="btn" data-owner-save disabled>${tt('保存', 'Save')}</button>
  </div>` : ''}
</div>`
}

export function wireOwnerProfileFields(root, app, {
    initial = null,
    onSaved = null,
    onChange = null,
} = {}) {
    const box = root.querySelector('[data-owner-prof]') || root
    const nameIn = box.querySelector('[data-owner-name]')
    const bioIn = box.querySelector('[data-owner-bio]')
    const saveBtn = box.querySelector('[data-owner-save]')
    const statusEl = box.querySelector('[data-owner-status]')
    const avPrev = box.querySelector('[data-owner-av-preview]')
    const uploadBtn = box.querySelector('[data-owner-av-upload]')
    const clearBtn = box.querySelector('[data-owner-av-clear]')
    const fileIn = box.querySelector('[data-owner-av-file]')

    let baseline = {
        display_name: String((initial || app?.me)?.display_name || '').trim(),
        bio: String((initial || app?.me)?.bio || '').trim(),
        avatarUrl: safeAvatarUrl((initial || app?.me)?.avatar?.url),
    }

    const paintPreview = () => {
        if (!avPrev) return
        if (baseline.avatarUrl) {
            avPrev.innerHTML = `<img src="${esc(baseline.avatarUrl)}" alt="${esc(nameIn?.value?.trim() || tt('我', 'Me'))}">`
            const img = avPrev.querySelector('img')
            if (img) img.onerror = () => { avPrev.innerHTML = `<span>${esc(ownerInitial(nameIn?.value?.trim()))}</span>` }
        } else {
            avPrev.innerHTML = `<span>${esc(ownerInitial(nameIn?.value?.trim()))}</span>`
        }
        if (clearBtn) clearBtn.hidden = !baseline.avatarUrl
    }

    const isDirty = () => {
        const curName = String(nameIn?.value || '').trim()
        const curBio = String(bioIn?.value || '').trim()
        return curName !== baseline.display_name || curBio !== baseline.bio
    }

    const syncSaveBtn = () => {
        const curName = String(nameIn?.value || '').trim()
        if (saveBtn) saveBtn.disabled = !isDirty() || !curName
        if (!baseline.avatarUrl) paintPreview()
        if (onChange) onChange({ display_name: curName, bio: String(bioIn?.value || '').trim(), dirty: isDirty() })
    }

    if (nameIn) nameIn.oninput = syncSaveBtn
    if (bioIn) bioIn.oninput = syncSaveBtn

    if (uploadBtn && fileIn) {
        uploadBtn.onclick = () => fileIn.click()
        fileIn.onchange = async () => {
            const file = fileIn.files && fileIn.files[0]
            fileIn.value = ''
            if (!file) return
            if (file.type && !ALLOWED_MIME.has(file.type)) {
                toast(tt('仅支持 PNG、JPEG、WebP 或 GIF 图片', 'Use PNG, JPEG, WebP, or GIF image'))
                return
            }
            if (file.size > MAX_OWNER_AVATAR_BYTES) {
                toast(tt('头像不能超过 8 MB', 'Avatar must be 8 MB or smaller'))
                return
            }
            uploadBtn.disabled = true
            if (statusEl) statusEl.textContent = tt('正在上传头像…', 'Uploading avatar…')
            const res = await uploadMeAvatar(file, { contentType: file.type || 'image/png' })
            uploadBtn.disabled = false
            if (!res.ok) {
                if (statusEl) statusEl.textContent = ''
                said(res)
                return
            }
            const nextProfile = res.data?.profile || { ...(app?.me || {}), avatar: { kind: 'asset', url: res.data?.url } }
            baseline.avatarUrl = safeAvatarUrl(nextProfile?.avatar?.url || res.data?.url)
            paintPreview()
            applyMeProfile(app, nextProfile)
            if (statusEl) statusEl.textContent = tt('头像已更新', 'Avatar updated')
            toast(tt('已更新头像', 'Avatar updated'))
        }
    }

    if (clearBtn) {
        clearBtn.onclick = async () => {
            clearBtn.disabled = true
            const res = await deleteMeAvatar()
            clearBtn.disabled = false
            if (!res.ok) return said(res)
            const nextProfile = res.data?.profile || { ...(app?.me || {}), avatar: { kind: 'none', url: null } }
            baseline.avatarUrl = ''
            paintPreview()
            applyMeProfile(app, nextProfile)
            if (statusEl) statusEl.textContent = tt('已恢复默认头像', 'Reset to default avatar')
            toast(tt('已恢复默认头像', 'Avatar reset'))
        }
    }

    const commit = async () => {
        const curName = String(nameIn?.value || '').trim()
        const curBio = String(bioIn?.value || '').trim()
        if (!curName) {
            toast(tt('请先填写你的称呼', 'Please enter your name'))
            nameIn?.focus()
            return null
        }
        if (saveBtn) saveBtn.disabled = true
        if (statusEl) statusEl.textContent = tt('正在保存…', 'Saving…')
        const res = await updateMe({ display_name: curName, bio: curBio })
        if (!res.ok) {
            if (statusEl) statusEl.textContent = ''
            syncSaveBtn()
            said(res)
            return null
        }
        const saved = res.data || { ...(app?.me || {}), display_name: curName, bio: curBio }
        baseline.display_name = String(saved.display_name || curName).trim()
        baseline.bio = String(saved.bio ?? curBio).trim()
        if (saved.avatar?.url) baseline.avatarUrl = safeAvatarUrl(saved.avatar.url)
        applyMeProfile(app, saved)
        syncSaveBtn()
        if (statusEl) statusEl.textContent = tt('已保存', 'Saved')
        toast(tt('已保存个人资料', 'Profile saved'))
        if (onSaved) onSaved(saved)
        return saved
    }

    if (saveBtn) saveBtn.onclick = commit
    if (nameIn) {
        nameIn.onkeydown = (e) => {
            if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) {
                e.preventDefault()
                if (saveBtn && !saveBtn.disabled) commit()
            }
        }
    }
    if (bioIn) {
        bioIn.onkeydown = (e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing && e.keyCode !== 229) {
                e.preventDefault()
                if (saveBtn && !saveBtn.disabled) commit()
            }
        }
    }

    return {
        commit,
        isDirty,
        values: () => ({
            display_name: String(nameIn?.value || '').trim(),
            bio: String(bioIn?.value || '').trim(),
        }),
    }
}

export async function openOwnerProfileDialog(app) {
    const latest = (await fetchMe(true)) || app?.me || {}
    if (latest && latest.participant_id) {
        app.me = { ...(app.me || {}), ...latest }
    }
    const d = dialog(
        `<h5>${tt('个人资料', 'My profile')}</h5>${renderOwnerProfileFieldsHtml(latest, { showSave: false, compact: true })}
        <div class="row"><button type="button" class="btn quiet" data-cancel>${tt('取消', 'Cancel')}</button><button type="button" class="btn" data-save data-default>${tt('保存', 'Save')}</button></div>`,
    )
    d.classList.add('owner-prof-dialog')
    const saveBtn = d.querySelector('[data-save]')
    const cancelBtn = d.querySelector('[data-cancel]')
    const ctrl = wireOwnerProfileFields(d, app, {
        initial: latest,
        onChange: ({ display_name }) => {
            if (saveBtn) saveBtn.disabled = !display_name
        },
        onSaved: () => closeDialog(d),
    })
    if (cancelBtn) cancelBtn.onclick = () => closeDialog(d)
    if (saveBtn) {
        saveBtn.disabled = !String(latest?.display_name || '').trim()
        saveBtn.onclick = async () => {
            if (!ctrl.isDirty()) return closeDialog(d)
            await ctrl.commit()
        }
    }
    d.querySelector('[data-owner-name]')?.focus()
    return d
}
