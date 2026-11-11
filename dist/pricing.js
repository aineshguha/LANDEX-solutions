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
    const label = category === 'all' ? 'all' : button.textContent.trim().toLowerCase();
    status.textContent = `Showing ${label} ${rowCount === 1 ? '— 1 material group' : `— ${rowCount} material groups`}.`;
  }));
})();
