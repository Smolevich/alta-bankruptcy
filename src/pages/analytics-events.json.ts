import type { APIRoute } from 'astro';
import { getCollection, render } from 'astro:content';
import { analyticsDictionary, anchorsOf, joinLabels, questionsOf } from '../lib/site-clicks.mjs';

// The click dictionary for the dashboard (analytics.smolevich.com): labels of the clicks the
// visit counter records and the site's goal. Public: names of buttons, nothing about visitors.
// Built from the Russian pages, so a new page, section or question brings its label along.
export const GET: APIRoute = async () => {
	const docs = await getCollection('docs', ({ id }) => !/^(en|sr)(\/|$)/.test(id));
	// Anchors that are not headings of a page, and a page the backend serves.
	const targets: [string, string][] = [
		['stats', 'Опыт вкладчиков: где открывают счета'],
		['anchor._top', 'Начало страницы'],
		['anchor.about', 'Кто делает сайт'],
		['anchor.why', 'Почему отозвали лицензию'],
		['anchor.univerzal-sources', 'Первоисточники по Univerzal'],
		['anchor.branches-map', 'Карта отделений'],
		['anchor.lawyer-role', 'Что делает адвокат'],
		['anchor.payout-calc', 'Калькулятор выплаты'],
		['anchor.before-signing-quotes', 'Что проверить перед подписью: цитаты AOD'],
		['anchor.no-web-banking', 'Выписки без онлайн-банка'],
		['anchor.fill-in', 'Бланк: заполнить онлайн'],
	];
	for (const doc of docs) {
		targets.push([doc.id.split('/').at(-1)!, doc.data.title]);
		const { headings } = await render(doc);
		targets.push(...headings.map(({ slug, text }): [string, string] => [`anchor.${slug}`, `Раздел «${text}»`]));
	}
	targets.push(...docs.flatMap((doc) => anchorsOf(doc.body ?? '')).map(([id, label]): [string, string] => [`anchor.${id}`, label]));
	const questions = docs.flatMap((doc) => questionsOf(doc.body ?? ''));
	// Links inside the text lead to questions too.
	targets.push(...questions.map(([id, label]): [string, string] => [`anchor.${id}`, label]));
	const dictionary = analyticsDictionary({ targets: joinLabels(targets), questions });
	return new Response(`${JSON.stringify(dictionary, null, 2)}\n`, {
		headers: { 'Content-Type': 'application/json; charset=utf-8' },
	});
};
