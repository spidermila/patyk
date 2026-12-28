import { ERRORS, textLabel } from '@/networks';

export function failedDevices(error) {
  const data = error.response && error.response.data;
  return ((data && data.results) || []).filter(r => r.error || r.verified === false);
}

// A 502 with results means the master list was changed and only some routers were not.
export function errorText(error, hint = '', removal = false) {
  const failed = failedDevices(error);
  if (!failed.length) {
    const data = error.response && error.response.data;
    return data && data.error ? ERRORS[data.error] || textLabel(data.error) : error.message;
  }
  return (removal ? 'Removed from the master list; still present on: ' : 'Saved in the master list; not applied on: ')
    + failed.map(r => `${r.device} (${r.error || 'not verified'})`).join(', ') + '.' + hint;
}
