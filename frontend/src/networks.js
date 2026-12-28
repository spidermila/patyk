import { reactive } from 'vue';
import axios from 'axios';

const TOKEN = /(?<![\w.-])@[1-9][0-9]*(?![\w-])/g; // a master rule's interface that names a network: @<network id>

// network token -> name, filled by loadNetworks
export const names = reactive({});

// whether Patyk manages no router, for the banner; unknown counts as some
export const routers = reactive({ none: false });

export function noteDevices(devices) {
  routers.none = devices?.length === 0;
}

export async function loadNetworks() {
  const { data } = await axios.get('/api/networks');
  Object.keys(names).forEach(token => { delete names[token]; });
  data.networks.forEach(n => { names[n.token] = n.name; });
  noteDevices(data.devices);
  return data;
}

// a token in a rule's interface or in a backend sentence, as the user's network name
export function textLabel(text) {
  return String(text).replace(TOKEN, token => names[token] || 'unknown network');
}

export function ifaceLabel(iface) {
  return iface ? textLabel(iface) : iface;
}

export const ERRORS = {
  network_name_taken: 'That name is already used by another network.',
  network_name_invalid: 'A network name has 1 to 40 characters.',
  network_taken_on_device: 'That router already has another list in this network.',
  network_in_use: 'Master rules still use this network.',
  makes_twin_rules: 'This would make two master rules the same rule on a router; link them first (if one is disabled and the other is not, make them agree before linking).',
  network_not_found: 'That network no longer exists.',
  no_devices: 'Patyk is not managing any router; check the Configuration page.',
  device_not_found: 'That router is no longer configured; reload the page.',
};
