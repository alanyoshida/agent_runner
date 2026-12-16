// @ts-check
import { defineConfig } from 'astro/config';
import starlight from '@astrojs/starlight';
import mermaid from 'astro-mermaid';

// Publicado no GitHub Pages em https://alanyoshida.github.io/agent_runner/
export default defineConfig({
	site: 'https://alanyoshida.github.io',
	base: '/agent_runner',
	integrations: [
		mermaid({ autoTheme: true }),
		starlight({
			title: 'ORCstrator',
			description:
				'Agentes de código com garantias: sandbox, orçamento, aprovação humana e conferência por artefato.',
			defaultLocale: 'root',
			locales: { root: { label: 'Português', lang: 'pt-BR' } },
			social: [{ icon: 'github', label: 'GitHub', href: 'https://github.com/alanyoshida/agent_runner' }],
			sidebar: [
				{ label: 'Início', link: '/' },
				{ label: 'Arquitetura', slug: 'arquitetura' },
				{ label: 'Como funciona', slug: 'como-funciona' },
				{ label: 'Tour', slug: 'tour' },
				{ label: 'Começar', slug: 'comecar' },
				{ label: 'Roadmap', slug: 'roadmap' },
			],
		}),
	],
});
