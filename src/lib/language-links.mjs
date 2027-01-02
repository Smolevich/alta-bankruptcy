/** Address of a docs entry: 'en/index' and 'en' are both '/en/'. */
export function pagePath(id) {
	const slug = id.replace(/(^|\/)index$/, '');
	return slug ? `/${slug}/` : '/';
}

/**
 * Items of the language switcher. An item has an href only when there is something to open:
 * a language other than the current one in which this page exists.
 * `locales` come from the Starlight config, the root one under the key 'root'.
 */
export function languageLinks({ locales, current, pathname, written }) {
	const prefixes = Object.keys(locales).filter((code) => code !== 'root');
	const [, first, ...rest] = pathname.split('/');
	const bare = prefixes.includes(first) ? `/${rest.join('/')}` : pathname;
	return Object.entries(locales).map(([code, { label, lang }]) => {
		const isCurrent = code === (current ?? 'root');
		const target = code === 'root' ? bare : `/${code}${bare}`;
		return { label, lang, current: isCurrent, href: !isCurrent && written.has(target) ? target : null };
	});
}
