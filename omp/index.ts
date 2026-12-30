import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent'
import { registerCommands, registerLifecycle } from './extension/registration'
import { registerRouteTools } from './extension/route-tools'
import { TeachTurns } from './extension/turns'

export default function teach(pi: ExtensionAPI) {
  const turns = new TeachTurns(pi)
  registerRouteTools(pi, turns)
  registerLifecycle(pi, turns)
  registerCommands(pi, turns)
}
