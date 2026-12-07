import { createContext, useContext } from 'react'

export type WorkspacePersona = 'ACCOUNTANT' | 'OWNER'

export const WORKSPACE_PERSONA_STORAGE_KEY = 'lp_workspace_persona_v1'

export interface WorkspacePersonaContextValue {
  persona: WorkspacePersona
  setPersona: (persona: WorkspacePersona) => void
  togglePersona: () => void
}

export const WorkspacePersonaContext = createContext<WorkspacePersonaContextValue>({
  persona: 'ACCOUNTANT',
  setPersona: () => {},
  togglePersona: () => {},
})

export function loadInitialWorkspacePersona(): WorkspacePersona {
  try {
    const raw = window.localStorage.getItem(WORKSPACE_PERSONA_STORAGE_KEY)
    if (raw === 'OWNER' || raw === 'ACCOUNTANT') return raw
  } catch {
    // Ignore storage access errors
  }
  return 'ACCOUNTANT'
}

export function saveWorkspacePersona(persona: WorkspacePersona): void {
  try {
    window.localStorage.setItem(WORKSPACE_PERSONA_STORAGE_KEY, persona)
  } catch {
    // Ignore storage access errors
  }
}

export function useWorkspacePersona(): WorkspacePersonaContextValue {
  return useContext(WorkspacePersonaContext)
}
