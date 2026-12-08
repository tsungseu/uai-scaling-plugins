import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const readJson = async path => JSON.parse(await readFile(path, 'utf8'));
const market = await readJson(resolve(root, '.agents/plugins/marketplace.json'));
assert.equal(market.name, 'uai-scaling-plugins');
assert.deepEqual(
  market.plugins.map(plugin => plugin.name).sort(),
  ['loop-engineering', 'scaling-me'],
);

for (const entry of market.plugins) {
  assert.equal(entry.source.source, 'local');
  assert.equal(entry.source.path, `./plugins/${entry.name}`);
  const pluginRoot = resolve(root, entry.source.path);
  const manifest = await readJson(resolve(pluginRoot, '.codex-plugin/plugin.json'));
  assert.equal(manifest.name, entry.name);
  const skill = resolve(pluginRoot, manifest.skills, `${entry.name}/SKILL.md`);
  const skillText = await readFile(skill, 'utf8');
  assert.match(skillText, new RegExp(`^name: ${entry.name}$`, 'm'));
  assert.equal(resolve(dirname(skill), '../..'), pluginRoot);
  const openaiYaml = resolve(dirname(skill), 'agents/openai.yaml');
  const openaiText = await readFile(openaiYaml, 'utf8');
  assert.match(openaiText, new RegExp(`default_prompt:\\s*"\\$${entry.name}\\s+`, 'm'));

  if (entry.name === 'loop-engineering') {
    const pkg = await readJson(resolve(pluginRoot, 'package.json'));
    assert.ok(
      manifest.version === pkg.version || manifest.version.startsWith(`${pkg.version}+`),
      'loop-engineering plugin.json version must match package.json base version',
    );
    for (const cli of [
      'agentctl.js',
      'codegraphctl.js',
      'knowledgectl.js',
      'loopctl.js',
      'sync-agents.js',
      'triggerctl.js',
      'validate-plugin.js',
    ]) {
      assert.ok((await stat(resolve(pluginRoot, 'dist/cli', cli))).isFile(), `missing dist/cli/${cli}`);
    }
  } else if (entry.name === 'scaling-me') {
    const pyproject = await readFile(resolve(pluginRoot, 'pyproject.toml'), 'utf8');
    const versionMatch = /^version\s*=\s*"([^"]+)"/m.exec(pyproject);
    assert.equal(versionMatch?.[1], manifest.version, 'scaling-me plugin.json version must match pyproject.toml');
    assert.ok((await stat(resolve(pluginRoot, 'scaling_me/cli.py'))).isFile(), 'missing scaling_me/cli.py');
  }
}

console.log('Marketplace sources, plugin manifests, skills, openai.yaml and runtime entry points verified.');
