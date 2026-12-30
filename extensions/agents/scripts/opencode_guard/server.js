// Puts every tool call of an OpenCode session agents.py started to agent_guard.py, and lets it run only on its yes.
//
// agents.py sets OpenCode to ask before each action, and nobody is there to answer, so without this plugin every call is
// refused. It must never throw: on OpenCode 2.5.1 a throw from this hook hangs the run. The call's own input comes only with
// execute.before, which runs first, so it's kept until the question about it comes.
import { spawnSync } from "node:child_process"

const REFUSED = "The guard couldn't check this call, so it's refused."

export default {
  id: "sanvio-agent-guard",
  async setup(ctx) {
    const { command } = ctx.options || {}
    const calls = new Map()
    await ctx.tool.hook("execute.before", (event) => {
      try {
        calls.set(event.id, { tool: event.tool, input: event.input })
        if (calls.size > 200) calls.delete(calls.keys().next().value)
      } catch (_) {}
    })
    await ctx.permission.hook("evaluate", (event) => {
      try {
        if (event.effect !== "ask" && event.effect !== "allow") return
        const call = calls.get(event.source && event.source.id)
        event.effect = "deny"
        event.message = REFUSED
        if (!call || !Array.isArray(command)) return
        const done = spawnSync(command[0], command.slice(1), {
          input: JSON.stringify({ tool_name: call.tool, tool_input: call.input, cwd: process.cwd() }),
          encoding: "utf-8",
          timeout: 20000,
        })
        if (done.status === 0 && !done.error) {
          event.effect = "allow"
          event.message = undefined
        } else {
          event.message = (done.stderr || "").trim().slice(0, 2000) || REFUSED
        }
      } catch (_) {
        event.effect = "deny"
        event.message = REFUSED
      }
    })
  },
}
