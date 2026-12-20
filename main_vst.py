"""Plugins VST2/VST3 da cadeia global (mixin do MainWindow)."""
import threading

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel,
    QListWidget, QListWidgetItem, QVBoxLayout,
)

import vstchain
from ui_common import (QCheckBox, _AUDIO_DEVICE_CACHE, _IO_POOL, _PluginJob, _PluginJobSignals, resource, make_icon, validate_dest, WatermarkPage, SERVER_TYPES, SERVER_SHORT, SAMPLERATES, FORMAT_SHORT, FORMATS, BITRATES, _station_vst_configs_equal)  # noqa: F401
from dest_dialog import DestDialog  # noqa: F401


class VstMixin:
    """Plugins VST2/VST3 da cadeia global (mixin do MainWindow)."""

    # ================================================================ plugins VST2 / VST3
    def _run_bg(self, work, done):
        """Executa 'work' numa thread e chama 'done(resultado)' na interface (a janela não trava)."""
        def run():
            try:
                res = work()
            except Exception as ex:                       # nunca deixa a thread morrer em silêncio
                res = ex
            self._bg_done.put((done, res))
        threading.Thread(target=run, daemon=True).start()

    def _set_vst_busy(self, text):
        self.lb_vst_busy.setText(text)
        for b in self.vst_btns:
            b.setEnabled(not text)

    def _load_plugins(self):
        entries = list(self.cfg.get("vst_plugins", []))
        self.chain.set_master(bool(self.cfg["vst_enabled"]))
        if entries:
            self._plugins_loading = True
            self._set_vst_busy("Carregando plugins…")

            def work():
                for entry in entries:
                    try:
                        self.chain.add(entry["path"], entry.get("enabled", True), entry.get("state"))
                    except Exception as ex:
                        self.chain.add_failed(entry, str(ex))
            def loaded(_):
                self._plugins_loading = False
                self._set_vst_busy("")
                self._vst_refresh()
                self.save()
            self._run_bg(work, loaded)
        else:
            self._plugins_loading = False
        self._vst_refresh()
    def _vst_refresh(self, select=None):
        self._loading = True
        self.vst_list.clear()
        for it in self.chain.items:
            tag = f"[{it['kind']}] " if it.get("kind") else ""
            extra = "   ⚠ " + it["error"] if it["error"] else ("   (janela aberta)" if it.get("editor_open") else "")
            li = QListWidgetItem(f"{tag}{it['name']}{extra}")
            li.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            li.setCheckState(Qt.Checked if it["enabled"] else Qt.Unchecked)
            li.setToolTip(it["path"])
            self.vst_list.addItem(li)
        if select is not None:
            self.vst_list.setCurrentRow(select)
        self._loading = False

    def _vst_toggled(self, item):
        if not self._loading:
            self.chain.set_enabled(self.vst_list.row(item), item.checkState() == Qt.Checked)

    def _vst_add_paths(self, paths):
        if not paths:
            return
        self._set_vst_busy(f"Carregando {len(paths)} plugin(s)… (o programa continua funcionando)")

        def work():
            errs = []
            for p in paths:
                try:
                    self.chain.add(p)
                except Exception as ex:
                    errs.append(f"{p}\n  → {ex}")
            return errs

        def done(errs):
            self._set_vst_busy("")
            self._vst_refresh()
            if isinstance(errs, Exception):
                errs = [str(errs)]
            if errs:
                self._warn("Não foi possível carregar:\n\n" + "\n\n".join(errs))
        self._run_bg(work, done)

    def _show_found(self, found, info, title):
        """Lista os plugins achados para o usuário marcar quais adicionar."""
        extra = []
        if info.get("x86"):
            extra.append(f"{info['x86']} plugin(s) de 32 bits ignorado(s) (o programa é de 64 bits)")
        if info.get("outras"):
            extra.append(f"{info['outras']} DLL(s) que não são plugins ignorada(s)")
        if not found:
            return self._warn("Nenhum plugin de 64 bits foi encontrado.\n\n" + ("\n".join(extra) if extra else
                              "Confira se a pasta tem plugins VST2 (.dll) ou VST3 (.vst3) de 64 bits."))
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.resize(680, 480)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel(f"{len(found)} plugin(s) encontrado(s). Marque os que quer adicionar:"))
        lw = QListWidget()
        lw.setSelectionMode(QListWidget.ExtendedSelection)
        for p, kind in found:
            li = QListWidgetItem(f"[{kind}] " + p.replace("\\", "/").split("/")[-1])
            li.setData(Qt.UserRole, p)
            li.setToolTip(p)
            lw.addItem(li)
        lay.addWidget(lw)
        if extra:
            n = QLabel(" · ".join(extra))
            n.setObjectName("hint")
            n.setWordWrap(True)
            lay.addWidget(n)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec():
            self._vst_add_paths([i.data(Qt.UserRole) for i in lw.selectedItems()])

    def _vst_scan(self):
        self._set_vst_busy("Procurando plugins instalados…")
        folders = list(self.cfg.get("plugin_folders", []))

        def done(res):
            self._set_vst_busy("")
            if isinstance(res, Exception):
                return self._warn(f"Falha ao procurar: {res}")
            self._show_found(res[0], res[1], "Plugins encontrados (64 bits)")
        self._run_bg(lambda: vstchain.scan_installed(folders), done)

    def _vst_scan_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Escolha a pasta onde estão os plugins (VST2 .dll ou VST3)")
        if not d:
            return
        folders = self.cfg.setdefault("plugin_folders", [])
        if d not in folders:
            folders.append(d)                                 # lembra a pasta: “Procurar instalados” também a varre
        self._set_vst_busy("Lendo a pasta…")

        def done(res):
            self._set_vst_busy("")
            if isinstance(res, Exception):
                return self._warn(f"Falha ao ler a pasta: {res}")
            self._show_found(res[0], res[1], "Plugins nesta pasta")
        self._run_bg(lambda: vstchain.scan_folder(d), done)

    def _vst_add_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Adicionar plugin VST2 (arquivo DLL)", "",
                                                "Plugins VST2 (*.dll);;Todos os arquivos (*.*)")
        self._vst_add_paths(paths)

    def _vst_add_vst3_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Selecione a pasta do plugin VST3 (terminada em .vst3)")
        if not path:
            return
        if not path.lower().endswith(".vst3"):
            return self._warn("Selecione a pasta do plugin VST3, cujo nome termina em .vst3.")
        self._vst_add_paths([path])

    def _vst_edit(self):
        i = self.vst_list.currentRow()
        if i < 0:
            return self._warn("Selecione um plugin da lista e clique em “Abrir janela do plugin”.")
        self._set_vst_busy("Abrindo a janela do plugin… (o programa continua funcionando)")

        def work():
            self.chain.show_editor(i)             # espera a resposta do processo de plugins (até 15 s): fora da interface
            return None

        def done(res):
            self._set_vst_busy("")
            if isinstance(res, Exception):
                return self._warn(f"Não foi possível abrir a janela do plugin: {res}")
            self._vst_refresh(select=i)
        self._run_bg(work, done)

    def _vst_move(self, d):
        i = self.vst_list.currentRow()
        if i >= 0:
            self._vst_refresh(select=self.chain.move(i, d))

    def _vst_remove(self):
        i = self.vst_list.currentRow()
        if i >= 0:
            self._set_vst_busy("Removendo…")
            self._run_bg(lambda: self.chain.remove(i), lambda _: (self._set_vst_busy(""), self._vst_refresh()))
