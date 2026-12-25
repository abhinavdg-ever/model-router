// Both services take the access password in X-API-Key. It is kept for this browser tab only.
const KEY = "model-router-ui-password";

export const savedPassword = () => sessionStorage.getItem(KEY) || "";
export const savePassword = (password) => sessionStorage.setItem(KEY, password);
export const forgetPassword = () => sessionStorage.removeItem(KEY);

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function detail(body, status) {
  const d = body?.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d) && d.length) {
    const first = d[0];
    return `${(first.loc || []).filter((p) => p !== "body").join(".") || "request"}: ${first.msg}`;
  }
  return `HTTP ${status}`;
}

async function call(base, path, { method = "GET", body, password = savedPassword(), signal } = {}) {
  const res = await fetch(`${base}${path}`, {
    method,
    signal,
    headers: { "X-API-Key": password, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = null;
  }
  if (!res.ok) {
    const message = res.status === 401 ? "Wrong password" : json ? detail(json, res.status)
      : res.status === 502 || res.status === 504 ? "The service is not running or did not answer in time" : `HTTP ${res.status}`;
    throw new ApiError(res.status, message);
  }
  return json;
}

export const router = (path, options) => call("/router", path, options);
export const inclusion = (path, options) => call("/inclusion", path, options);

export async function health() {
  const up = async (base) => {
    try {
      return (await fetch(`${base}/health`)).ok;
    } catch {
      return false;
    }
  };
  const [r, i] = await Promise.all([up("/router"), up("/inclusion")]);
  return { router: r, inclusion: i };
}

// A picture from the SOP folder as an object URL, for an <img> (the caller revokes it)
export async function sopFileUrl(path) {
  const res = await fetch(`/inclusion/v1/sops/file?path=${encodeURIComponent(path)}`, { headers: { "X-API-Key": savedPassword() } });
  if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  return URL.createObjectURL(await res.blob());
}

// A file from the SOP folder, fetched with the password and opened in a new tab (a plain link cannot send it)
export async function openSopFile(path) {
  const tab = window.open("", "_blank");   // opened now, while the click still counts, so it is not blocked
  try {
    const res = await fetch(`/inclusion/v1/sops/file?path=${encodeURIComponent(path)}`, { headers: { "X-API-Key": savedPassword() } });
    if (!res.ok) throw new ApiError(res.status, res.status === 404 ? "File not found in the SOP folder" : `HTTP ${res.status}`);
    const url = URL.createObjectURL(await res.blob());
    if (tab) tab.location = url;
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (e) {
    tab?.close();
    throw e;
  }
}
