// Confere o site construído em dist/ antes de publicar no GitHub Pages:
// - as páginas do menu existem;
// - todo caminho absoluto interno respeita o base (/agent_runner/);
// - nenhum script, folha de estilo ou fonte vem de outra origem;
// - toda imagem interna existe em dist/.
import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = '/agent_runner/';
const DIST = fileURLToPath(new URL('../dist/', import.meta.url));
const ROTAS = [
	'index.html',
	'arquitetura/index.html',
	'como-funciona/index.html',
	'tour/index.html',
	'comecar/index.html',
	'roadmap/index.html',
];
const EXTERNO = /^(https?:)?\/\//i;

function arquivos(dir, ext) {
	return readdirSync(dir).flatMap((nome) => {
		const p = join(dir, nome);
		if (statSync(p).isDirectory()) return arquivos(p, ext);
		return ext.some((e) => p.endsWith(e)) ? [p] : [];
	});
}

function noDist(url) {
	const caminho = decodeURI(url.split(/[?#]/)[0]).slice(BASE.length);
	const alvo = join(DIST, caminho);
	return existsSync(alvo) && (statSync(alvo).isFile() || existsSync(join(alvo, 'index.html')));
}

const falhas = [];
if (!existsSync(DIST)) {
	console.error(`check-dist: ${DIST} não existe; rode o build antes`);
	process.exit(1);
}

for (const rota of ROTAS) {
	if (!existsSync(join(DIST, rota))) falhas.push(`rota ausente: ${rota}`);
}

const paginas = arquivos(DIST, ['.html']);
for (const arquivo of paginas) {
	const html = readFileSync(arquivo, 'utf8');
	const onde = relative(DIST, arquivo);

	for (const [, , url] of html.matchAll(/\s(href|src)="([^"]*)"/g)) {
		if (url.startsWith('/') && !url.startsWith('//') && !url.startsWith(BASE)) {
			falhas.push(`${onde}: caminho fora do base: ${url}`);
		}
	}
	for (const [, srcset] of html.matchAll(/\ssrcset="([^"]*)"/g)) {
		for (const url of srcset.split(',').map((s) => s.trim().split(/\s+/)[0])) {
			if (url.startsWith('/') && !url.startsWith(BASE)) falhas.push(`${onde}: srcset fora do base: ${url}`);
		}
	}
	for (const [tag] of html.matchAll(/<(script|link|iframe)\b[^>]*>/gi)) {
		const url = tag.match(/\s(?:src|href)="([^"]*)"/i)?.[1] ?? '';
		const ehCanonical = /\srel="(canonical|alternate|sitemap|me)"/i.test(tag);
		if (EXTERNO.test(url) && !ehCanonical) falhas.push(`${onde}: recurso de outra origem: ${tag.slice(0, 160)}`);
	}
	for (const [, url] of html.matchAll(/@import\s+(?:url\()?["']?([^"')\s]+)/gi)) {
		if (EXTERNO.test(url)) falhas.push(`${onde}: @import de outra origem: ${url}`);
	}
	for (const [, url] of html.matchAll(/<img\b[^>]*\ssrc="([^"]*)"/gi)) {
		if (url.startsWith(BASE) && !noDist(url)) falhas.push(`${onde}: imagem inexistente: ${url}`);
	}
}

for (const arquivo of arquivos(DIST, ['.css', '.js'])) {
	const texto = readFileSync(arquivo, 'utf8');
	const onde = relative(DIST, arquivo);
	for (const [, url] of texto.matchAll(/@import\s+(?:url\()?["']?((?:https?:)?\/\/[^"')\s]+)/gi)) {
		falhas.push(`${onde}: @import de outra origem: ${url}`);
	}
	if (arquivo.endsWith('.css')) {
		for (const [, url] of texto.matchAll(/url\(\s*["']?((?:https?:)?\/\/[^"')\s]+)/gi)) {
			falhas.push(`${onde}: url() de outra origem: ${url}`);
		}
	}
	for (const [, url] of texto.matchAll(/import\(\s*["']((?:https?:)?\/\/[^"']+)["']/g)) {
		falhas.push(`${onde}: import() de outra origem: ${url}`);
	}
}

if (falhas.length) {
	console.error(`check-dist: ${falhas.length} falha(s)`);
	for (const f of falhas) console.error(`  - ${f}`);
	process.exit(1);
}
console.log(`check-dist ok: ${paginas.length} páginas`);
