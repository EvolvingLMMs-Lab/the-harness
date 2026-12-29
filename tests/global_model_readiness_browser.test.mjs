// Real Chromium regression for the shared global model label (offline synthetic API).
import assert from 'node:assert/strict'
import test from 'node:test'

import { inChromium, skip } from './chromium_page.mjs'

const fixture = `<!doctype html><html lang="en"><meta charset="utf-8">
<link rel="stylesheet" href="/tokens.css"><link rel="stylesheet" href="/app.css">
<div class="app"><main id="profile"></main><div class="pg-layer"></div></div>
<output id="result">RUNNING</output>
<script type="module">
import * as profile from '/js/pages/profile.js'
import { newAgent } from '/js/new_agent.js'
import { setLanguage } from '/js/i18n.js'
const $ = s => document.querySelector(s)
const local = {id:'local',provider:'ollama',model:'local-model',model_name:'Local model'}
let llm = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash',ready:false}
let chosen = ''
const app = {identity:{id:'default',name:'Default'},identities:[{id:'default',name:'Default'}],
    switchIdentity:async()=>{},reloadIdentities:async()=>{},refresh:async()=>{},modelHint:()=>{}}
async function api(path, asked) {
    if (path === '/api/agent/presets' && asked) return {wrong:{}}
    if (path === '/api/app') return {llm}
    if (path === '/api/app/models') return {models:[local]}
    if (path === '/api/agent/presets') return {title:{zh:'新建伙伴',en:'New partner'},persona:[],fields:[['name','text'],['avatar','avatar'],['model','model']].map(([id,kind])=>({id,kind,label:{zh:id,en:id}}))}
    if (path === '/api/app/persona') return {files:[]}
    if (path === '/api/app/elsewhere') return {found:[]}
    return {}
}
window.fetch = async (url, given) => Response.json(await api(new URL(url, location.href).pathname, given?.body))
const ctx = {id:'default',name:'Default',app,advanced:[],get:api,value:key=>key==='agent.model'?chosen:'',setting:()=>'',spec:()=>({}),group:()=>''}
const check = (cond,msg) => { if(!cond) throw new Error(msg) }
try {
    setLanguage('en')
    for (const theme of ['light','dark']) {
        document.documentElement.dataset.theme = theme
        llm = {provider:'openrouter',model:'deepseek/deepseek-v4.1-flash',ready:false}
        chosen = ''
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Follow global default (Not set)'),theme+': profile')
        await newAgent(app)
        check($('[data-model]').textContent.trim() === 'Select model…',theme+': new partner: '+$('[data-model]').textContent)
        chosen = 'local'
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Local model'),theme+': explicit override')
        chosen = ''
        llm = {...local,ready:true}
        $('#profile').innerHTML = await profile.draw(ctx)
        check($('[data-own-model]').textContent.includes('Follow global default (Local model)'),theme+': ready default')
        await newAgent(app)
        check($('[data-model]').textContent.trim() === 'Local model',theme+': ready new partner: '+$('[data-model]').textContent)
    }
    $('#result').textContent = 'PASS'
} catch (error) { $('#result').textContent = 'FAIL: '+error.stack }
</script>`

test('Chromium renders only usable global defaults in profile and the card of a new partner, both themes', { skip }, async () => {
    assert.equal(await inChromium(fixture), 'PASS')
})
