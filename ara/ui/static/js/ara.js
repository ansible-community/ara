/* Copyright (c) 2025 The ARA Records Ansible authors
GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt) */

(function() {
    'use strict';

    // =========================================================================
    // Theme Management (dark/light)
    // =========================================================================
    /* Inspired by https://getbootstrap.com/docs/5.3/customize/color-modes/#javascript */
    /*!
     * Color mode toggler for Bootstrap's docs (https://getbootstrap.com/)
     * Copyright 2011-2023 The Bootstrap Authors
     * Licensed under the Creative Commons Attribution 3.0 Unported License.
     */

    var getStoredTheme = function() {
        return localStorage.getItem('theme');
    };

    var setStoredTheme = function(theme) {
        localStorage.setItem('theme', theme);
    };

    var getPreferredTheme = function() {
        var storedTheme = getStoredTheme();
        if (storedTheme) {
            return storedTheme;
        }
        return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    };

    var setTheme = function(theme) {
        var toggleBtn = document.getElementById('dark-light-toggle-btn');
        var pygmentsDark = document.getElementById('pygments-dark-css');
        var pygmentsLight = document.getElementById('pygments-light-css');

        if (theme === 'auto' && window.matchMedia('(prefers-color-scheme: dark)').matches) {
            document.documentElement.setAttribute('data-bs-theme', 'dark');
        } else {
            document.documentElement.setAttribute('data-bs-theme', theme);
            if (toggleBtn) toggleBtn.setAttribute('checked', 'true');
        }

        if (theme === 'light') {
            if (toggleBtn) toggleBtn.removeAttribute('checked');
            if (pygmentsDark) pygmentsDark.disabled = true;
            if (pygmentsLight) pygmentsLight.disabled = false;
        } else {
            if (toggleBtn) toggleBtn.setAttribute('checked', 'true');
            if (pygmentsDark) pygmentsDark.disabled = false;
            if (pygmentsLight) pygmentsLight.disabled = true;
        }
    };

    // Set theme immediately (before DOMContentLoaded)
    setTheme(getPreferredTheme());

    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', function() {
        var storedTheme = getStoredTheme();
        if (storedTheme !== 'light' && storedTheme !== 'dark') {
            setTheme(getPreferredTheme());
        }
    });

    // =========================================================================
    // Auto-Refresh Feature
    // =========================================================================

    function AutoRefresh() {
        this.timeoutId = null;
        this.countdownId = null;
        this.badge = document.getElementById('refresh-badge');
        this.icon = document.getElementById('refresh-icon');
        this.dropdown = document.getElementById('auto-refresh');
        this.timeRemaining = 0;

        if (!this.dropdown) return;
        this.init();
    }

    AutoRefresh.prototype.init = function() {
        var self = this;

        this.dropdown.addEventListener('click', function(event) {
            var button = event.target.closest('[data-refresh-interval]');
            if (button) {
                var interval = parseInt(button.dataset.refreshInterval, 10);
                self.setRefreshInterval(interval);
                self.updateActiveState(button);
                self.updateBadge(interval);
            }
        });

        var savedInterval = localStorage.getItem('araRefreshInterval');
        if (savedInterval) {
            var interval = parseInt(savedInterval, 10);
            this.setRefreshInterval(interval);
            var btn = this.dropdown.querySelector('[data-refresh-interval="' + interval + '"]');
            if (btn) this.updateActiveState(btn);
            this.updateBadge(interval);
        }
    };

    AutoRefresh.prototype.setRefreshInterval = function(seconds) {
        var self = this;

        if (this.timeoutId) {
            clearTimeout(this.timeoutId);
        }
        if (this.countdownId) {
            clearInterval(this.countdownId);
        }

        if (this.icon) this.icon.classList.remove('refresh-spin');
        localStorage.setItem('araRefreshInterval', seconds);

        if (seconds > 0) {
            this.timeRemaining = seconds;
            this.startCountdown();

            this.timeoutId = setInterval(function() {
                window.location.reload();
            }, seconds * 1000);
        }
    };

    AutoRefresh.prototype.startCountdown = function() {
        var self = this;

        this.countdownId = setInterval(function() {
            self.timeRemaining--;

            if (self.timeRemaining === 3 && self.icon) {
                self.icon.classList.add('refresh-spin');
            }

            if (self.timeRemaining <= 0) {
                clearInterval(self.countdownId);
                self.setRefreshInterval(parseInt(localStorage.getItem('araRefreshInterval'), 10));
            }
        }, 1000);
    };

    AutoRefresh.prototype.updateActiveState = function(activeButton) {
        var buttons = this.dropdown.querySelectorAll('[data-refresh-interval]');
        buttons.forEach(function(button) {
            button.classList.remove('active');
        });
        activeButton.classList.add('active');
    };

    AutoRefresh.prototype.updateBadge = function(seconds) {
        if (!this.badge) return;

        if (seconds === 0) {
            this.badge.textContent = '';
            this.badge.classList.add('d-none');
        } else {
            this.badge.classList.remove('d-none');
            this.badge.textContent = seconds < 60 ? seconds + 's' : (seconds / 60) + 'm';
        }
    };

    // =========================================================================
    // Copy to Clipboard
    // =========================================================================

    window.copyToClipboard = function(text, button, container) {
        // The single copy implementation every copy button uses. Feedback is
        // an icon swap on the triggering `button` -- a check, or a cross when
        // the clipboard refused -- reverted after 1.5s; there is no toast.
        // The returned Promise never rejects, so inline onclick handlers
        // cannot leak unhandled rejections.
        //
        // `container` matters inside modals: bootstrap's focus trap steals
        // focus back to the modal whenever the helper textarea lives outside
        // it, and an unfocused textarea's selection is silently not copied
        // (execCommand still reports success). Append the helper to a node
        // inside the open modal -- or document.body when there is no modal.
        var textToCopy = typeof text === 'string' ? text : JSON.stringify(text);

        var swapIcon = function(ok) {
            if (!button) return;
            var icon = button.querySelector('i');
            if (!icon) return;
            icon.className = ok ? 'bi bi-check2' : 'bi bi-x2';
            setTimeout(function() {
                icon.className = 'bi bi-clipboard';
            }, 1500);
        };

        if (navigator.clipboard && window.isSecureContext) {
            return navigator.clipboard.writeText(textToCopy).then(function() {
                swapIcon(true);
            }, function(err) {
                swapIcon(false);
                console.error('Failed to copy:', err);
            });
        }

        var textArea = document.createElement('textarea');
        textArea.value = textToCopy;
        textArea.style.position = 'fixed';
        textArea.style.left = '-999999px';
        textArea.style.top = '-999999px';
        var host = container || document.body;
        host.appendChild(textArea);
        textArea.focus();
        textArea.select();
        var ok = false;
        try {
            ok = document.execCommand('copy');
        } catch (err) {
            ok = false;
        }
        textArea.remove();
        swapIcon(ok);
        if (!ok) {
            console.error('Failed to copy: the copy command was rejected');
        }
        return Promise.resolve();
    };

    // =========================================================================
    // Tooltips
    // =========================================================================

    function initTooltips() {
        var tooltipTriggerList = document.querySelectorAll('[title]');
        tooltipTriggerList.forEach(function(el) {
            if (el.scrollWidth > el.clientWidth || el.hasAttribute('title')) {
                new bootstrap.Tooltip(el, {
                    placement: 'top',
                    trigger: 'hover'
                });
            }
        });
    }

    // =========================================================================
    // Host Facts Dashboard
    // =========================================================================

    function initHostFacts() {
        var searchInput = document.getElementById('factSearch');
        var clearButton = document.getElementById('clearSearch');
        var tableBody = document.getElementById('factsTableBody');
        var noResults = document.getElementById('noResults');
        var expandIcon = document.getElementById('expandIcon');
        var allFactsCollapse = document.getElementById('allFactsCollapse');
        var allInterfaces = document.getElementById('allInterfaces');
        var interfaceExpandIcon = document.getElementById('interfaceExpandIcon');

        // Handle interface expansion
        if (allInterfaces) {
            allInterfaces.addEventListener('show.bs.collapse', function() {
                if (interfaceExpandIcon) interfaceExpandIcon.className = 'bi bi-chevron-down';
            });

            allInterfaces.addEventListener('hide.bs.collapse', function() {
                if (interfaceExpandIcon) interfaceExpandIcon.className = 'bi bi-chevron-right';
            });
        }

        // Check for fact anchor in URL
        function checkForFactAnchor() {
            var hash = window.location.hash;

            var previousHighlighted = document.querySelectorAll('.fact-row-highlighted');
            previousHighlighted.forEach(function(row) {
                row.classList.remove('fact-row-highlighted');
            });

            if (hash && hash.length > 1) {
                var factId = hash.substring(1);
                var factElement = document.getElementById(factId);

                if (factElement && allFactsCollapse) {
                    if (!allFactsCollapse.classList.contains('show')) {
                        new bootstrap.Collapse(allFactsCollapse, { show: true });
                    }

                    setTimeout(function() {
                        factElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
                        var row = factElement.closest('tr');
                        if (row) {
                            row.classList.add('fact-row-highlighted');
                        }
                    }, 350);
                }
            }
        }

        checkForFactAnchor();
        window.addEventListener('hashchange', checkForFactAnchor);

        // Toggle icon when collapse opens/closes
        if (allFactsCollapse) {
            allFactsCollapse.addEventListener('show.bs.collapse', function() {
                expandIcon.className = 'bi bi-chevron-up';
                expandIcon.parentElement.querySelector('span').textContent = 'Hide All Facts';
            });

            allFactsCollapse.addEventListener('hide.bs.collapse', function() {
                expandIcon.className = 'bi bi-chevron-down';
                expandIcon.parentElement.querySelector('span').textContent = 'Show All Facts';
                var highlighted = document.querySelectorAll('.fact-row-highlighted');
                highlighted.forEach(function(row) {
                    row.classList.remove('fact-row-highlighted');
                });
            });
        }

        // Search functionality
        if (searchInput && tableBody) {
            function filterFacts() {
                var searchTerm = searchInput.value.toLowerCase().trim();
                var rows = tableBody.querySelectorAll('.fact-row-item');
                var visibleCount = 0;

                rows.forEach(function(row) {
                    var factName = row.dataset.factName;
                    var factContent = row.querySelector('.fact-name').textContent.toLowerCase();
                    var valueContent = row.querySelector('.fact-raw-value').textContent.toLowerCase();

                    if (searchTerm === '' ||
                        factName.indexOf(searchTerm) > -1 ||
                        factContent.indexOf(searchTerm) > -1 ||
                        valueContent.indexOf(searchTerm) > -1) {
                        row.style.display = '';
                        visibleCount++;
                    } else {
                        row.style.display = 'none';
                    }
                });

                if (visibleCount === 0 && searchTerm !== '') {
                    noResults.style.display = 'block';
                    tableBody.style.display = 'none';
                } else {
                    noResults.style.display = 'none';
                    tableBody.style.display = '';
                }
            }

            searchInput.addEventListener('input', filterFacts);

            if (clearButton) {
                clearButton.addEventListener('click', function() {
                    searchInput.value = '';
                    filterFacts();
                    searchInput.focus();
                });
            }

            searchInput.addEventListener('keydown', function(e) {
                if (e.key === 'Escape') {
                    searchInput.value = '';
                    filterFacts();
                }
            });
        }
    }

    // =========================================================================
    // CLI Arguments modal
    // =========================================================================

    // The modal partial renders once per playbook row on the index page, so
    // everything here is scoped through classes inside each .ara-cli-args
    // root: no document ids.
    function initCliArguments() {
        document.querySelectorAll('.ara-cli-args').forEach(function (root) {
            var body = root.querySelector('.ara-cli-body');
            var toggle = root.querySelector('.ara-cli-toggle');
            var search = root.querySelector('.ara-cli-search');

            if (toggle && body) {
                toggle.addEventListener('click', function () {
                    // Search writes inline row styles that beat the class rules;
                    // reset an active filter so the toggle really toggles.
                    if (search && search.value !== '') {
                        search.value = '';
                        search.dispatchEvent(new Event('input'));
                    }
                    var show = body.classList.toggle('ara-cli-show-defaults');
                    toggle.setAttribute('aria-expanded', show ? 'true' : 'false');
                    var label = toggle.querySelector('.ara-cli-toggle-label');
                    var icon = toggle.querySelector('.ara-cli-toggle-icon');
                    if (label) label.textContent = show ? toggle.dataset.labelHide : toggle.dataset.labelShow;
                    if (icon) icon.className = show ? 'bi bi-chevron-up ara-cli-toggle-icon' : 'bi bi-chevron-down ara-cli-toggle-icon';
                });
            }

            if (search && body) {
                var rows = body.querySelectorAll('tbody tr');
                var noResults = root.querySelector('.ara-cli-no-results');
                search.addEventListener('input', function () {
                    var term = search.value.toLowerCase().trim();
                    var visible = 0;
                    rows.forEach(function (row) {
                        if (term === '') {
                            // Restore the class-driven default state.
                            row.style.display = '';
                            return;
                        }
                        var text = (row.dataset.arg || '') + ' ' + row.textContent;
                        var hit = text.toLowerCase().indexOf(term) > -1;
                        row.style.display = hit ? 'table-row' : 'none';
                        if (hit) visible++;
                    });
                    if (noResults) noResults.style.display = (term !== '' && visible === 0) ? '' : 'none';
                });
                search.addEventListener('keydown', function (e) {
                    if (e.key === 'Escape') {
                        search.value = '';
                        search.dispatchEvent(new Event('input'));
                    }
                });
            }

            // Shared copy implementation (same as the host facts widget),
            // icon feedback included. The copied text is the code element's
            // textContent: exactly what the box displays -- continuation
            // backslashes and the two-space indent are valid shell, so the
            // command stays pasteable. The helper textarea goes inside the
            // command box so bootstrap's modal focus trap cannot steal
            // focus mid-copy.
            var copy = root.querySelector('.ara-cli-copy');
            if (copy) {
                copy.addEventListener('click', function () {
                    var box = root.querySelector('.ara-cli-command');
                    window.copyToClipboard(box.querySelector('code').textContent, copy, box);
                });
            }
        });
    }

    // =========================================================================
    // Single DOMContentLoaded listener
    // =========================================================================

    document.addEventListener('DOMContentLoaded', function() {
        // Theme toggle button
        var toggleBtn = document.getElementById('dark-light-toggle-btn');
        if (toggleBtn) {
            toggleBtn.addEventListener('click', function() {
                if (document.documentElement.getAttribute('data-bs-theme') === 'dark') {
                    setTheme('light');
                    setStoredTheme('light');
                } else {
                    setTheme('dark');
                    setStoredTheme('dark');
                }
            });
        }

        new AutoRefresh();
        initTooltips();
        initHostFacts();
        initCliArguments();
    });
})();
