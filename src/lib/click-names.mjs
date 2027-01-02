// Names of the buttons and expandable blocks the visit counter records, for elements that have no
// id: Starlight draws some of them and the branch map redraws others, so the name is looked up by
// selector at the click instead of standing in the markup. The labels go to /analytics-events.json.

/** [selector, name, label]; the first match wins. */
export const BUTTONS = [
	['[data-open-modal]', 'search', 'Поиск'],
	['[data-close-modal]', 'search-close', 'Закрыть поиск'],
	['.pagefind-ui__search-clear', 'search-clear', 'Очистить поиск'],
	['.pagefind-ui__button', 'search-more', 'Ещё результаты поиска'],
	['.sl-menu-button', 'menu', 'Меню на телефоне'],
	['.expressive-code .copy button', 'copy-text', 'Скопировать текст'],
	['.doc-preview', 'doc-preview', 'Просмотр документа'],
	['.checklist-print', 'checklist-print', 'Чек-лист: распечатать'],
	['.checklist-clear', 'checklist-clear', 'Чек-лист: снять отметки'],
	['.de-start', 'form-start', 'Бланк: заполнить онлайн'],
	['.de-primary', 'form-pdf', 'Бланк: скачать PDF'],
	['.de-bar [data-close]', 'form-close', 'Бланк: закрыть'],
	['[data-tab="form"]', 'form-tab-form', 'Бланк: вкладка «Форма»'],
	['[data-tab="doc"]', 'form-tab-doc', 'Бланк: вкладка «Документ»'],
	['.f-reset', 'branches-reset', 'Отделения: сбросить фильтры'],
	['.q-report', 'queue-find-branch', 'Очередь: найти моё отделение'],
	['.q-stub', 'queue-hint', 'Очередь: подсказка на карте'],
	['.bl-mark, .q-mark', 'queue-mark', 'Очередь: отметить'],
	['.q-pick', 'queue-pick', 'Очередь: выбор состояния'],
	['.q-send', 'queue-send', 'Очередь: отправить'],
	['.q-cancel, .q-ask-cancel', 'queue-cancel', 'Очередь: отмена'],
	['.q-mic', 'queue-voice', 'Очередь: голосом'],
	['.q-grip', 'branch-card-size', 'Карточка отделения: развернуть'],
	['.q-back', 'branch-card-back', 'Карточка отделения: назад'],
	['.q-x', 'branch-card-close', 'Карточка отделения: закрыть'],
	['.q-legend-link', 'map-legend', 'Карта: как читать'],
	['.q-other', 'queue-other-branch', 'Очередь: другое отделение'],
	['.q-card button[data-id]', 'queue-choose-branch', 'Очередь: выбор отделения'],
	['.q-pin', 'map-pin', 'Карта: отделение'],
	['.maplibregl-ctrl-zoom-in, .maplibregl-ctrl-zoom-out', 'map-zoom', 'Карта: масштаб'],
	['.maplibregl-ctrl-geolocate', 'map-my-place', 'Карта: где я'],
	['.de-form button', 'form-edit', 'Бланк: кнопка в форме'],
	['.pslots-go', 'slots-show', 'Показать слоты'],
	['[data-close]', 'doc-close', 'Закрыть просмотр документа'],
];

export const BLOCKS = [
	['[data-lang-menu] > summary', 'language', 'Выбор языка'],
	['.sidebar summary', 'menu-group', 'Группа в меню'],
	['#starlight__on-this-page--mobile', 'page-contents', 'Содержание страницы'],
	['.bl-obs > summary, .q-obs > summary', 'branch-notes', 'Отделение: наши наблюдения'],
	['.bl-row > summary', 'branch', 'Отделение в списке'],
	['.bl-closed > summary', 'branches-closed', 'Закрытые отделения'],
	['.q-details > summary', 'branch-details', 'Карточка отделения: подробности'],
	['.qmap-legend > summary', 'map-legend', 'Карта: как читать'],
	['.bc-more > summary', 'branches-more', 'Отделения: ещё'],
	['.form-fields > summary', 'form-fields', 'Бланк: что заполнять'],
	['.collapsible > summary', 'archive', 'Архив'],
];

/** Links that open a picture or lead to the top: their address says nothing on the dashboard. */
export const LINKS = [
	['[href$=".webp"], [href$=".png"], [href$=".jpg"]', 'image', 'Картинка крупно'],
	['[href^="#own-src"]', 'footnote', 'Сноска с источником'],
	['[href="#_top"]', 'top', 'Начало страницы'],
];

/** The switcher's links carry these names in the markup. */
export const LANGUAGES = [
	['language-ru', 'Язык: русский'],
	['language-en', 'Язык: английский'],
	['language-sr-latn', 'Язык: сербский'],
];

/** @returns {string | undefined} */
export function clickName(element) {
	if (element.tagName === 'A') return LINKS.find(([selector]) => element.matches(selector))?.[1];
	return (element.tagName === 'SUMMARY' ? BLOCKS : BUTTONS).find(([selector]) => element.matches(selector))?.[1];
}

/** Puts the name on the element before all-clicks.ts reads it: `window` captures ahead of `document`. */
export function nameClicks() {
	window.addEventListener(
		'click',
		(e) => {
			const element = e.target instanceof Element ? e.target.closest('a[href], button, summary') : null;
			const name = element && !element.dataset.analyticsName && clickName(element);
			if (name) element.dataset.analyticsName = name;
		},
		true,
	);
}
