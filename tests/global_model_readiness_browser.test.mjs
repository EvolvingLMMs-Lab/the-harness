// Real Chromium regression for the shared global model label (offline synthetic API).
import assert from 'node:assert/strict'
import test from 'node:test'

import { inChromium, skip } from './chromium.mjs'

const fixture = `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/tokens.css"><link rel="stylesheet" href="/app.css">
<div class="app"><main id="profile"></main><div id="wizard"></div></div>
<output id="result">RUNNING</output>
<script type="module">
import * as profile from '/js/pages/profile.js'
import { openBotWizard } from '/js/bot_wizard.js'
import { setLanguage } from '/js/i18n.js'
const $ = s => document.querySelector(s)
const local = {id:'local',provider:'ollama',model:'local-model',model_name:'Local model'}
let llm = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash',ready:false}
let chosen = ''
const app = {identity:{id:'default',name:'Default'},identities:[{id:'default',name:'Default'}],
    switchIdentity:async()=>{},reloadIdentities:async()=>{},refresh:async()=>{},modelHint:()=>{}}
async function api(path) {
    if (path === '/api/app') return {llm}
    if (path === '/api/app/models') return {models:[local]}
    if (path === '/api/app/persona') return {files:[]}
    if (path === '/api/app/elsewhere') return {found:[]}
    return {}
}
window.fetch = async url => Response.json(await api(new URL(url, location.href).pathname))
const ctx = {id:'default',name:'Default',app,get:api,value:key=>key==='agent.model'?chosen:'',setting:()=>''}
const check = (cond,msg) => { if(!cond) throw new Error(msg) }
try {
    setLanguage('en')
    for (const theme of ['light','dark']) {
        document.documentElement.dataset.theme = theme
        llm = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash',ready:false}
        chosen = ''
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Follow global default (Not set)'),theme+': profile')
        await openBotWizard(app,{mode:'new',existingDialog:$('#wizard')})
        check($('[data-model]').textContent.includes('Follow global default (Not set)'),theme+': wizard')
        chosen = 'local'
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Local model'),theme+': explicit override')
        chosen = ''
        llm = {...local,ready:true}
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Follow global default (Local model)'),theme+': ready default')
        await openBotWizard(app,{mode:'new',existingDialog:$('#wizard')})
        check($('[data-model]').textContent.includes('Follow global default (Local model)'),theme+': ready wizard')
    }
    $('#result').textContent = 'PASS'
} catch (error) { $('#result').textContent = 'FAIL: '+error.stack }
</script>`

test('Chromium renders only usable global defaults in profile and wizard, both themes', { skip }, async () => {
    assert.equal(await inChromium(fixture), 'PASS')
})
