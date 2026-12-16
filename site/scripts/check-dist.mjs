// Confere o site construído em dist/ antes de publicar no GitHub Pages:
// - as páginas do menu existem;
// - todo caminho absoluto interno respeita o base (/agent_runner/);
// - nenhum recurso embutido (script, estilo, fonte, imagem, mídia, iframe) vem de outra origem,
//   inclusive url() e @import em <style> e style="" e import() literal em JS; links <a> podem;
// - toda imagem interna (src e srcset) existe em dist/;
// - todo link <a> interno, relativo ou absoluto, aponta para algo que existe em dist/.
// Não confere URL montada em JS em tempo de execução.
// CHECK_DIST_DIR troca o diretório conferido (usado nos testes).
import { readFileSync, readdirSync, existsSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = '/agent_runner/';
const DIST = process.env.CHECK_DIST_DIR || fileURLToPath(new URL('../dist/', import.meta.url));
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

	// Atributos com aspas duplas ou simples.
	const attr = (texto, nome) => [...texto.matchAll(new RegExp(`\\s${nome}=(?:"([^"]*)"|'([^']*)')`, 'gi'))]
		.map((m) => m[1] ?? m[2]);
	const urlsDoSrcset = (srcset) => srcset.split(',').map((s) => s.trim().split(/\s+/)[0]).filter(Boolean);

	for (const url of [...attr(html, 'href'), ...attr(html, 'src')]) {
		if (url.startsWith('/') && !url.startsWith('//') && !url.startsWith(BASE)) {
			falhas.push(`${onde}: caminho fora do base: ${url}`);
		}
	}
	for (const srcset of attr(html, 'srcset')) {
		for (const url of urlsDoSrcset(srcset)) {
			if (url.startsWith('/') && !url.startsWith('//') && !url.startsWith(BASE)) falhas.push(`${onde}: srcset fora do base: ${url}`);
		}
	}
	// Recursos embutidos: o navegador do leitor busca sozinho, então nada de outra origem.
	for (const [tag, nome] of html.matchAll(/<(script|link|iframe|img|source|video|audio|track|embed|object)\b[^>]*>/gi)) {
		if (nome.toLowerCase() === 'link' && /\srel=["']?(canonical|alternate|sitemap|me)\b/i.test(tag)) continue;
		const urls = [...attr(tag, 'src'), ...attr(tag, 'href'), ...attr(tag, 'data'), ...attr(tag, 'poster'),
			...attr(tag, 'srcset').flatMap(urlsDoSrcset)];
		if (urls.some((u) => EXTERNO.test(u))) falhas.push(`${onde}: recurso de outra origem: ${tag.slice(0, 160)}`);
	}
	// CSS dentro do HTML: blocos <style> e atributos style="".
	const cssInline = [...html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)].map((m) => m[1]).concat(attr(html, 'style'));
	for (const css of cssInline) {
		for (const [, url] of css.matchAll(/url\(\s*["']?((?:https?:)?\/\/[^"')\s]+)/gi)) {
			falhas.push(`${onde}: url() de outra origem: ${url}`);
		}
	}
	for (const [, url] of html.matchAll(/@import\s+(?:url\()?["']?([^"')\s]+)/gi)) {
		if (EXTERNO.test(url)) falhas.push(`${onde}: @import de outra origem: ${url}`);
	}
	// Links <a> internos: resolvidos a partir do endereço da página, como o navegador faz.
	const pagina = new URL(BASE + onde.split(sep).join('/'), 'http://site');
	for (const [tag] of html.matchAll(/<a\b[^>]*>/gi)) {
		for (const href of attr(tag, 'href')) {
			if (!href || href.startsWith('#') || /^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith('//')) continue;
			const alvo = new URL(href, pagina);
			if (!alvo.pathname.startsWith(BASE) || !noDist(alvo.pathname)) falhas.push(`${onde}: link interno quebrado: ${href}`);
		}
	}
	for (const [tag] of html.matchAll(/<img\b[^>]*>/gi)) {
		for (const url of [...attr(tag, 'src'), ...attr(tag, 'srcset').flatMap(urlsDoSrcset)]) {
			if (url.startsWith(BASE) && !noDist(url)) falhas.push(`${onde}: imagem inexistente: ${url}`);
		}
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
