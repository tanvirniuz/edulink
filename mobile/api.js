/* Pure transport functions, shared by the native UI and Node tests. */
function normalizeConnection(url, key, allowHTTP = false) {
  const parsed = new URL(url.trim());
  if (parsed.username || parsed.password || parsed.search || parsed.hash || parsed.pathname !== '/') {
    throw new Error('Use just the server address, without a path, credentials, or query.');
  }
  const octets = parsed.hostname.split('.').map(Number);
  const ipv4 = /^\d+\.\d+\.\d+\.\d+$/.test(parsed.hostname) && octets.every(n => Number.isInteger(n) && n >= 0 && n <= 255);
  const localIPv4 = ipv4 && (octets[0] === 10 || (octets[0] === 192 && octets[1] === 168) ||
    (octets[0] === 172 && octets[1] >= 16 && octets[1] <= 31));
  if (parsed.protocol !== 'https:' && !(parsed.protocol === 'http:' && allowHTTP && localIPv4)) {
    throw new Error('Use HTTPS, or explicitly allow trusted-Wi-Fi HTTP with a private laptop IP.');
  }
  if (key.trim().length < 32) throw new Error('Enter the phone access key from the laptop (not your AI API key).');
  return {url: parsed.origin, key: key.trim()};
}

async function request(connection, path, method = 'GET', data, fetchImpl = fetch) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetchImpl(connection.url + path, {
      method, signal: controller.signal, redirect: 'error',
      headers: {Authorization: 'Bearer ' + connection.key, 'X-Edulink-Client':'dashboard',
        ...(data === undefined ? {} : {'Content-Type':'application/json'})},
      ...(data === undefined ? {} : {body:JSON.stringify(data)}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'The classroom request failed.');
    return result;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('Laptop did not respond. Check Wi-Fi and the phone server.');
    throw error;
  } finally { clearTimeout(timeout); }
}

module.exports = {normalizeConnection, request};

function validateSnapshot(value) {
  const arrays = ['students','sessions','attendance','plan','readiness'];
  if (!value || arrays.some(name => !Array.isArray(value[name])) || typeof value.teaching_state !== 'string') {
    throw new Error('This server is not a compatible EduLink classroom API. Check its address and version.');
  }
  return value;
}
module.exports.validateSnapshot = validateSnapshot;
