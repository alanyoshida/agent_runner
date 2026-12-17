// Testes do check-dist: monta um dist/ mínimo num diretório temporário, injeta uma violação
// por vez e confere que o script falha apontando o problema.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const SCRIPT = fileURLToPath(new URL('./check-dist.mjs', import.meta.url));
const ROTAS = ['', 'arquitetura/', 'como-funciona/', 'tour/', 'comecar/', 'roadmap/'];

function montarDist(extra = '') {
	const dir = mkdtempSync(join(tmpdir(), 'check-dist-'));
	for (const rota of ROTAS) {
		mkdirSync(join(dir, rota), { recursive: true });
		const corpo = rota === 'tour/' ? extra : '';
		writeFileSync(join(dir, rota, 'index.html'),
			`<html><head><link rel="canonical" href="https://exemplo.github.io/agent_runner/${rota}"></head>` +
			`<body><a href="https://github.com/alanyoshida/agent_runner">repo</a>` +
			`<img src="/agent_runner/_astro/ok.webp">${corpo}</body></html>`);
	}
	mkdirSync(join(dir, '_astro'));
	writeFileSync(join(dir, '_astro', 'ok.webp'), '');
	return dir;
}

function rodar(dir) {
	const r = spawnSync(process.execPath, [SCRIPT], { env: { ...process.env, CHECK_DIST_DIR: dir }, encoding: 'utf8' });
	return { status: r.status, saida: r.stdout + r.stderr };
}

test('dist limpo passa, com link externo comum e canonical', () => {
	const r = rodar(montarDist());
	assert.equal(r.status, 0, r.saida);
	assert.match(r.saida, /check-dist ok: 6 páginas/);
});

test('links internos relativos e absolutos que existem passam', () => {
	const r = rodar(montarDist('<a href="../comecar/#passos">x</a><a href="/agent_runner/roadmap/">y</a><a href="#topo">z</a><a href="mailto:a@b.c">m</a>'));
	assert.equal(r.status, 0, r.saida);
});

const casos = [
	['imagem de outra origem', '<img src="https://cdn.exemplo.com/x.png">', /outra origem/],
	['source de outra origem no srcset', '<picture><source srcset="https://cdn.exemplo.com/x.webp 1x"></picture>', /outra origem/],
	['fonte de outra origem em <style> inline', '<style>@font-face{src:url(https://fonts.gstatic.com/a.woff2)}</style>', /url\(\) de outra origem/],
	['url() de outra origem em style=""', '<div style="background:url(//cdn.exemplo.com/f.png)"></div>', /url\(\) de outra origem/],
	['caminho fora do base com aspas simples', "<img src='/x.png'>", /fora do base/],
	['script de outra origem com aspas simples', "<script src='https://unpkg.com/x.js'></script>", /outra origem/],
	['imagem interna inexistente só no srcset', '<img srcset="/agent_runner/_astro/falta.webp 2x">', /imagem inexistente/],
	['link relativo quebrado', '<a href="comecar/">x</a>', /link interno quebrado: comecar\//],
	['link absoluto interno quebrado', '<a href="/agent_runner/comecarr/">x</a>', /link interno quebrado/],
];

for (const [nome, html, esperado] of casos) {
	test(`falha: ${nome}`, () => {
		const r = rodar(montarDist(html));
		assert.equal(r.status, 1, r.saida);
		assert.match(r.saida, esperado);
	});
}
