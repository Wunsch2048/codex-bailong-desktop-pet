"""Qt servers for the local tray and single-instance commands."""
import sys
from PySide6.QtNetwork import QLocalServer,QLocalSocket


class LocalServer(QLocalServer):
    def incomingConnection(self,descriptor):
        if sys.platform!='win32' or not hasattr(QLocalServer,'addPendingConnection'):
            return super().incomingConnection(descriptor)
        # With a global Qt event filter, a native-only accepted socket can be
        # wrapped too late on Windows. The pipe notifier then arrives in Python
        # as a QLocalSocket instead of a QEvent and invalidates the wrapper.
        # Create it through PySide before the first notifier is registered.
        peer=QLocalSocket(self)
        if not peer.setSocketDescriptor(descriptor):
            peer.deleteLater()
            return
        self.addPendingConnection(peer)
