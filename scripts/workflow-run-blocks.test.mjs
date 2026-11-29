import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { parse } from 'yaml';

const DIR = new URL('../.github/workflows/', import.meta.url);
// A public repo prints the rendered text of run: in the job log; only values passed through env: from
// secrets are masked there. vars and secrets must never be interpolated into the script itself.
const INTERPOLATED = /\$\{\{\s*(vars|secrets)\./;

export function leakingSteps(workflow) {
	return Object.entries(workflow.jobs ?? {}).flatMap(([job, { steps = [] }]) =>
		steps
			.filter((step) => typeof step.run === 'string' && INTERPOLATED.test(step.run))
			.map((step) => `${job}: ${step.name ?? step.run.split('\n')[0]}`),
	);
}

test('a run block interpolating vars is reported', () => {
	const wf = { jobs: { deploy: { steps: [{ name: 'Install', run: 'echo ID=${{ vars.MAIL_OWNER_TG_ID }}' }] } } };
	assert.deepEqual(leakingSteps(wf), ['deploy: Install']);
});

test('a value passed through env is not reported', () => {
	const wf = { jobs: { deploy: { steps: [{ name: 'Install', env: { ID: '${{ secrets.ID }}' }, run: 'echo "$ID"' }] } } };
	assert.deepEqual(leakingSteps(wf), []);
});

// Regression: deploy-backend.yml rendered Telegram ids and Vault paths into the public log (PP-1455).
test('no workflow interpolates vars or secrets into run', () => {
	const files = readdirSync(DIR).filter((f) => f.endsWith('.yml'));
	const leaks = files.flatMap((f) => leakingSteps(parse(readFileSync(new URL(f, DIR), 'utf8'))).map((s) => `${f} ${s}`));
	assert.deepEqual(leaks, []);
});
