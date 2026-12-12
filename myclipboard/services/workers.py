from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, Qt, Signal


class Workers(QObject):
    completed = Signal(object, object, object)

    def __init__(self):
        super().__init__()
        self.active = True
        self.lanes = {
            name: ThreadPoolExecutor(max_workers=count, thread_name_prefix=name)
            for name, count in (
                ("capture", 1), ("images", 1), ("write", 1), ("search", 1),
                ("thumbnails", 2), ("paste", 1),
            )
        }
        self.completed.connect(self.deliver, Qt.ConnectionType.QueuedConnection)

    def run(self, lane, function, callback, *arguments):
        future = self.lanes[lane].submit(function, *arguments)

        def done(result):
            if not self.active:
                return
            error = result.exception()
            self.completed.emit(callback, None if error else result.result(), error)

        future.add_done_callback(done)

    def deliver(self, callback, value, error):
        if self.active:
            callback(value, error)

    def close(self):
        self.active = False
        for executor in self.lanes.values():
            executor.shutdown(wait=True, cancel_futures=False)
