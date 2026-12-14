import exec from 'k6/execution';
import http from 'k6/http';
import { sleep } from 'k6';

const config = JSON.parse(__ENV.PLAN_CONFIG);
const endpoint = __ENV.PLAN_URL;
const terminal = ['completed', 'partial', 'failed'];
const seeded = config.jobs || [];
export const options = {
  scenarios: config.scenarios,
  discardResponseBodies: false,
  systemTags: ['method', 'status', 'name', 'scenario'],
};

function write(record) {
  console.log(JSON.stringify(record));
}

function getJob(id, phase) {
  const response = http.get(`${endpoint}/v1/jobs/${id}`, {
    tags: { name: 'GET /v1/jobs/:id' }, timeout: '15s',
  });
  write({ event: 'get', phase, status: response.status, id, duration: response.timings.duration,
          error: response.error || null, at: Date.now(), phaseStart: exec.scenario.startTime });
  if (response.status !== 200) return null;
  const result = response.json();
  if (result.id !== id) {
    write({ event: 'bad-read', id, actual: result.id, phase });
  }
  if (config.kind === 'read' &&
      (result.total_items !== 10 || result.items.length !== 10 ||
       seeded.find((job) => job.id === id).urls.some((url) => !result.items.some((item) =>
         item.url === url && item.platform === 'youtube' &&
         (!item.result || item.result.input_url === url))))) {
    write({ event: 'bad-read', id, phase });
  }
  return result;
}

function urls() {
  const phaseIndex = Object.keys(config.scenarios).indexOf(exec.scenario.name);
  const first = (config.offset + phaseIndex) * 100000000 +
    exec.scenario.iterationInTest * 1000;
  const count = config.errors ? 8 : config.size;
  const unique = [];
  for (let index = 0; index < count; index++) {
    const number = first + index + 1;
    unique.push(`https://www.youtube.com/watch?v=${String(number).padStart(11, '0')}`);
  }
  if (config.errors) unique.push(unique[0], unique[1]);
  return unique;
}

export default function () {
  const phase = exec.scenario.name;
  const index = exec.scenario.iterationInTest;
  if (config.kind === 'read') {
    const seededJob = seeded[index % seeded.length];
    getJob(seededJob.id, phase);
    return;
  }

  const links = urls();
  const body = { items: links.map((url) => ({ url, platform: 'youtube' })) };
  const sent = Date.now();
  const response = http.post(endpoint + '/v1/jobs', JSON.stringify(body), {
    headers: { 'Content-Type': 'application/json' },
    tags: { name: 'POST /v1/jobs' }, timeout: '15s',
  });
  const job = response.status === 202 ? response.json() : null;
  if (job && (job.status !== 'queued' || job.total_items !== links.length || !job.id)) {
    write({ event: 'bad-post', phase, urls: links, job });
  }
  const at = Date.now();
  write({ event: 'post', phase, sent, at, status: response.status, id: job && job.id,
          urls: links, duration: response.timings.duration, error: response.error || null,
          phaseStart: exec.scenario.startTime });
  if (!job || config.kind !== 'closed') return;
  const deadline = at + 1800000;
  let firstRead = true;
  while (Date.now() < deadline) {
    if (!firstRead) sleep(1);
    firstRead = false;
    const result = getJob(job.id, phase);
    if (!result) return;
    if (terminal.includes(result.status)) {
      write({ event: 'complete', id: job.id, phase, status: result.status,
              elapsed: Date.now() - at, at: Date.now() });
      return;
    }
  }
}
