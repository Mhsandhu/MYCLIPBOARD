import argparse
import hashlib
import os
import sys
from pathlib import Path

from PySide6.QtGui import QFont, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from myclipboard import APP_ID, APP_NAME
from myclipboard.services.controller import Controller


def instance_name(root):
    digest = hashlib.sha256(os.path.normcase(str(root)).encode("utf-8")).hexdigest()[:24]
    return f"{APP_ID}-{digest}"


def signal_existing(name, background):
    client = QLocalSocket()
    client.connectToServer(name)
    if not client.waitForConnected(140):
        return False
    if not background:
        client.write(b"open")
        client.waitForBytesWritten(140)
    client.disconnectFromServer()
    return True


def accept_connections(server, controller):
    while server.hasPendingConnections():
        socket = server.nextPendingConnection()

        def receive(peer=socket):
            if peer.readAll() == b"open":
                controller.open_popup()

        socket.readyRead.connect(receive)
        socket.disconnected.connect(socket.deleteLater)
        if socket.bytesAvailable():
            receive()
        if socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            socket.deleteLater()


def main():
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--background", action="store_true", help="Launch without showing the popup.")
    parser.add_argument("--data-dir", type=Path, help="Use an isolated development data directory.")
    options = parser.parse_args()
    root = (options.data_dir or Path(os.environ["LOCALAPPDATA"]) / APP_ID).resolve()

    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    name = instance_name(root)
    if signal_existing(name, options.background):
        return 0
    server = QLocalServer(app)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    if not server.listen(name):
        if signal_existing(name, options.background):
            return 0
        QMessageBox.critical(None, APP_NAME, "The application instance could not be started.")
        return 1

    icon = QIcon(str(Path(__file__).resolve().parent / "assets" / "myclipboard.ico"))
    app.setWindowIcon(icon)
    controller = Controller(app, root, icon, isolated=options.data_dir is not None)
    server.newConnection.connect(lambda: accept_connections(server, controller))
    if not options.background:
        controller.open_popup()
    result = app.exec()
    server.close()
    return result


if __name__ == "__main__":
    sys.exit(main())
