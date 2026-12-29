// Settings › Command-line Tasks (Global): what a task of `the-harness run` or a coding session asks before it does it, its limits,
// the real mouse and keyboard, and where it works. What a partner may do is its own (Customize › Tools & Permissions).
import { tt } from '../i18n.js'

export const identity = false

export async function draw(ctx) {
    return ``
        + ctx.group(tt('审批', 'Approvals'), [
            'approvals.mode', 'approvals.ask', 'approvals.programs', 'approvals.rules',
        ])
        + ctx.group(tt('上限', 'Limits'), [
            'limits.max_steps', 'limits.max_minutes', 'session.agents', 'limits.agent_depth', 'workspace.workers',
        ])
        + ctx.group(tt('键盘鼠标与隐私', 'Input & Privacy'), [
            'physical.level', 'physical.idle_seconds', 'physical.yield_on_user_input', 'physical.corner_stop',
            'physical.rules', 'physical.max_hold_seconds', 'privacy.level', 'privacy.rules',
        ])
        + ctx.group(tt('工作区', 'Workspaces'), [
            'session.environment', 'computer.mode', 'environments.attach', 'environments.rules',
            'computer.monitor', 'computer.step_limit', 'computer.workspaces', 'computer.record_screen', 'computer.max_side',
            'computer.browser_locale', 'computer.browser_windows', 'computer.chromes', 'computer.browser_display', 'computer.browser_area',
            'computer.displays', 'computer.vm_image', 'computer.display_backend', 'computer.vm_hypervisor',
            'computer.vm_memory', 'computer.vm_cpus', 'computer.vm_accel', 'computer.vm_user',
        ])
}
