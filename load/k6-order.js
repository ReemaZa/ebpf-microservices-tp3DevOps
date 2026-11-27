// Script k6 : charge en MODÈLE OUVERT (arrival-rate).
// On fixe le nombre de requêtes/seconde ARRIVANT, indépendamment de la vitesse des réponses.
// C'est ce qui reflète le trafic réel (les utilisateurs n'attendent pas les autres) et ce qui permet
// de voir la saturation : si le serveur ralentit, les requêtes continuent d'arriver et la file grossit.
//
// Variables : MODE=constant|ramp   RATE=50   DURATION=3m   TARGET=http://order-api.perf-lab.svc.cluster.local
import http from 'k6/http';
import { check } from 'k6';

const TARGET = __ENV.TARGET || 'http://order-api.perf-lab.svc.cluster.local';
const MODE = __ENV.MODE || 'constant';
const RATE = parseInt(__ENV.RATE || '50');
const DURATION = __ENV.DURATION || '3m';

// Rampe : paliers 20 -> 150 RPS (10 s de montée + 80 s de maintien par palier)
function rampStages() {
  const stages = [];
  for (const t of [10, 20, 30, 40, 60, 80, 100, 150]) {
    stages.push({ target: t, duration: '10s' });
    stages.push({ target: t, duration: '80s' });
  }
  return stages;
}

const scenario = MODE === 'ramp'
  ? { executor: 'ramping-arrival-rate', startRate: 10, timeUnit: '1s',
      preAllocatedVUs: 200, maxVUs: 3000, stages: rampStages() }
  : { executor: 'constant-arrival-rate', rate: RATE, timeUnit: '1s', duration: DURATION,
      preAllocatedVUs: 100, maxVUs: 1000 };

export const options = {
  scenarios: { load: scenario },
  summaryTrendStats: ['avg', 'min', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  discardResponseBodies: true,
};

const ITEMS = ['book', 'laptop', 'phone', 'coffee'];
const HEADERS = { headers: { 'Content-Type': 'application/json' } };

export default function () {
  const body = JSON.stringify({
    customer_id: `cust-${Math.floor(Math.random() * 10000)}`,
    item: ITEMS[Math.floor(Math.random() * ITEMS.length)],
    quantity: 1 + Math.floor(Math.random() * 5),
  });
  const res = http.post(`${TARGET}/order`, body, HEADERS);
  check(res, { 'status is 200': (r) => r.status === 200 });
}
