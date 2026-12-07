/* Progressive enhancement (<2 KB) for /ledger/ filtering & sorting */
(function () {
  var table = document.getElementById("ledger-table");
  if (!table) return;
  var tbody = table.querySelector("tbody");
  var buttons = document.querySelectorAll("[data-filter]");
  var countEl = document.getElementById("ledger-count");
  var currentFilter = "all";

  function applyFilter() {
    var rows = tbody.querySelectorAll("tr");
    var visible = 0;
    for (var i = 0; i < rows.length; i++) {
      var cat = rows[i].getAttribute("data-category") || "";
      var show = currentFilter === "all" || cat === currentFilter;
      rows[i].style.display = show ? "" : "none";
      if (show) visible++;
    }
    if (countEl) {
      countEl.textContent = visible + " / " + rows.length + " runs";
    }
  }

  for (var i = 0; i < buttons.length; i++) {
    buttons[i].addEventListener("click", function () {
      currentFilter = this.getAttribute("data-filter") || "all";
      for (var j = 0; j < buttons.length; j++) {
        buttons[j].classList.toggle("active", buttons[j] === this);
      }
      applyFilter();
    });
  }

  var headers = table.querySelectorAll("th[data-sort]");
  var sortDir = {};
  for (var h = 0; h < headers.length; h++) {
    headers[h].classList.add("sortable");
    headers[h].addEventListener("click", function () {
      var key = this.getAttribute("data-sort");
      var idx = this.cellIndex;
      var asc = !sortDir[key];
      sortDir[key] = asc;
      var rows = Array.prototype.slice.call(tbody.querySelectorAll("tr"));
      rows.sort(function (a, b) {
        var av = (a.cells[idx].getAttribute("data-val") || a.cells[idx].textContent).trim();
        var bv = (b.cells[idx].getAttribute("data-val") || b.cells[idx].textContent).trim();
        var an = parseFloat(av);
        var bn = parseFloat(bv);
        if (!isNaN(an) && !isNaN(bn)) {
          return asc ? an - bn : bn - an;
        }
        return asc ? av.localeCompare(bv) : bv.localeCompare(av);
      });
      for (var r = 0; r < rows.length; r++) tbody.appendChild(rows[r]);
    });
  }
})();
