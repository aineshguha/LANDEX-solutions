(() => {
  const section = document.querySelector('#pricing');
  if (!section) return;
  const buttons = [...section.querySelectorAll('[data-material-filter]')];
  const groups = [...section.querySelectorAll('[data-material-category]')];
  const status = section.querySelector('#pricing-filter-status');
  buttons.forEach(button => button.addEventListener('click', () => {
    const category = button.dataset.materialFilter;
    buttons.forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    let rowCount = 0;
    groups.forEach(group => {
      group.hidden = category !== 'all' && group.dataset.materialCategory !== category;
      if (!group.hidden) rowCount += group.querySelectorAll('[data-material-row]').length;
    });
    const noun = rowCount === 1 ? 'material group' : 'material groups';
    status.textContent = category === 'all'
      ? `Showing all ${rowCount} ${noun}.`
      : `Showing ${rowCount} ${noun} in ${button.textContent.trim()}.`;
  }));
})();
