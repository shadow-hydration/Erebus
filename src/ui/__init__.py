"""erebus UI (Cherax-style shell). Backend talks to it only via src.ui.controller."""

from src import i18n as _i18n

_i18n.install_widget_binding()        # widget text set from t(...) re-translates live on language change
