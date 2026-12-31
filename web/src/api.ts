export interface Me {
  id: string;
  name: string;
  email: string | null;
  created_at: string;
}
export interface OtherMember {
  id: string;
  name: string;
  voice_status: string;
}
export interface MyVoice {
  profile_id: string;
  status: "off" | "learning" | "training" | "ready" | "failed";
  consent: boolean;
  paused: boolean;
  speech_seconds: number;
  needed_seconds: number;
  training_progress: number;
  waiting_for: "live_session" | "power" | null;
  error: string | null;
  shared_with: string[];
}
export interface Voice {
  profile_id: string;
  member_name: string;
  mine: boolean;
  model: string;
  has_reference: boolean;
  /** Set for test voices made from openly licensed recordings. */
  licence: string | null;
}
export interface Invitation {
  id: string;
  name: string;
  agreed: boolean;
  /** They said a few words, so the app can recognise them in a meeting. */
  known: boolean;
  paused: boolean;
  expired: boolean;
  expires_at: string;
  voice_status: MyVoice["status"];
  training_progress: number;
  speech_seconds: number;
  needed_seconds: number;
}
export interface Invitations {
  /** Links are off until this computer has an address that friends can reach. */
  enabled: boolean;
  items: Invitation[];
}
export interface Statement {
  version: string;
  text: string;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      ...(body === undefined
        ? {}
        : { body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }),
    });
  } catch {
    throw new ApiError(0, "The engine is not running on this computer.");
  }
  if (!response.ok) {
    const problem = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = problem?.detail;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : "That did not work. Check what you entered.",
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  me: () => call<Me>("GET", "/me"),
  register: (name: string, password: string) => call<Me>("POST", "/members", { name, password }),
  signIn: (name: string, password: string) => call<Me>("POST", "/session", { name, password }),
  signOut: () => call<void>("DELETE", "/session"),
  rename: (name: string) => call<Me>("PATCH", "/me", { name }),
  deleteAccount: () => call<void>("DELETE", "/me"),
  members: () => call<OtherMember[]>("GET", "/members"),
  statement: () => call<Statement>("GET", "/consent"),
  myVoice: () => call<MyVoice>("GET", "/my-voice"),
  agree: (version: string) => call<void>("POST", "/my-voice/consent", { version }),
  setPaused: (paused: boolean) => call<void>("PUT", "/my-voice/paused", { paused }),
  retryTraining: () => call<void>("POST", "/my-voice/retry"),
  deleteVoice: () => call<void>("DELETE", "/my-voice"),
  share: (id: string) => call<void>("PUT", `/my-voice/shared-with/${id}`),
  unshare: (id: string) => call<void>("DELETE", `/my-voice/shared-with/${id}`),
  voices: () => call<Voice[]>("GET", "/voices"),
  invitations: () => call<Invitations>("GET", "/invitations"),
  invite: (name: string) => call<{ link: string }>("POST", "/invitations", { name }),
  newLink: (id: string) => call<{ link: string }>("POST", `/invitations/${id}/link`),
  uninvite: (id: string) => call<void>("DELETE", `/invitations/${id}`),
  referenceUrl: (profileId: string) => `/api/voices/${profileId}/reference`,
};
