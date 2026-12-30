// Pide confirmar los formularios que tienen data-confirmar="¿Seguro?"
document.addEventListener('submit', (e) => {
  const pregunta = e.target.dataset.confirmar;
  if (pregunta && !window.confirm(pregunta)) e.preventDefault();
});
