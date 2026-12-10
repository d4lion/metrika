document.addEventListener("DOMContentLoaded", () => {
    if (window.lucide) {
        window.lucide.createIcons();
    }

    if (window.simpleDatatables && window.simpleDatatables.DataTable) {
        document.querySelectorAll("table[data-datatable]").forEach((tableEl) => {
            new window.simpleDatatables.DataTable(tableEl, {
                searchable: true,
                fixedHeight: false,
                perPage: 15,
                perPageSelect: [10, 15, 25, 50, 100],
                labels: {
                    placeholder: "Buscar...",
                    searchTitle: "Buscar",
                    perPage: "por página",
                    noRows: "Sin registros",
                    info: "{start}–{end} de {rows}",
                },
            });
        });
    }
});
