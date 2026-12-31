"""Group replies: the members box (confirm, remove, add anyone missing) and the one-time setup."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout)

from address import address_of, typed_number
from contacts import ContactBook, name_key
from group_chat import SHORTCUT_PATTERN
from group_send import address_for, member_choice, person, saved_numbers

CHECK_UNNAMED = ("iPhone listed these people for this unnamed group. Check that's everyone (open the group "
                 "in Messages and tap the names at the top). If someone is missing, reply on the phone.")
CHECK_NAMED = ("iPhone never tells the PC who is in a named group, so check: open the group in Messages, "
               "tap its name at the top, and make sure exactly these people are ticked. A reply sent to the "
               "wrong set of people starts a separate thread instead of reaching the group.")
SHORTCUT_STEPS = """One-time setup on your iPhone (Shortcuts app → Automation → +):
1. Message → Sender: choose yourself (your own contact) → Message Contains: {keyword}
   → Run Immediately → New Blank Automation.
2. Match Text: pattern  {pattern}  in Shortcut Input → Content.
3. Get Group from Matched Text: Group At Index 1.
4. Split Text: that group, by Custom  ,
5. Get Group from Matched Text: Group At Index 2 (input: Matches).
6. Send Message: message = the group from step 5, recipients = Split Text. Turn off Show When Run.
{keyword} is your secret code: your automation only reacts to it, so nobody else's text can make your
phone send messages. Keep it private. Replies to groups and to people who text from an email
address are texted to your own number below, and your automation sends them on."""


def _row_text(entry: str, book: ContactBook | None, new: bool, chosen: list[str] = ()) -> str:
    name = person(entry)
    number, why = address_for(entry, book, chosen)
    if number is not None:
        detail = number if number != name else ""
    elif book is None:
        detail = "contacts not loaded"
    elif saved_numbers(name, book) > 1:
        detail = f"has {saved_numbers(name, book)} numbers"
    elif why:
        detail = "not found in contacts"
    else:
        detail = ""
    return f"{name}{'  (new)' if new else ''}{'  ·  ' + detail if detail else ''}"


class GroupMembersDialog(QDialog):
    def __init__(self, label: str, members: tuple[str, ...], book: ContactBook | None,
                 editable: bool = True, new: tuple[str, ...] = ()):
        super().__init__()
        self.setWindowTitle(f"Members of {label}")
        self.setWindowFlag(Qt.WindowStaysOnTopHint)  # never hidden behind other windows while you wait
        self.book = book
        self.new = {name_key(n) for n in new}
        self.list = QListWidget()
        for name in members:
            self._add_row(self._as_contact(name), editable)
        self.entry = QLineEdit(placeholderText="Add someone (name, number or email), or select a person "
                                               "and type the number or email to use for them")
        self.add_button = QPushButton("Add")
        self.problem = QLabel(textFormat=Qt.PlainText, wordWrap=True, styleSheet="color: #b00020;")
        row = QHBoxLayout()
        row.addWidget(self.entry)
        row.addWidget(self.add_button)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("These are all the members")
        self.explanation = QLabel(CHECK_NAMED if editable else CHECK_UNNAMED, textFormat=Qt.PlainText, wordWrap=True)
        if new:
            self.explanation.setText("Someone new posted in this group, so check the members again. " +
                                     self.explanation.text())
        layout = QVBoxLayout(self)
        if book is None:
            layout.addWidget(QLabel("Your contacts aren't loaded from the iPhone, so no numbers can be found yet. "
                                    "Use Reload contacts in the tray menu (if it fails, turn Bluetooth off and on "
                                    "on the iPhone).", textFormat=Qt.PlainText, wordWrap=True,
                                    styleSheet="color: #b00020;"))
        layout.addWidget(self.explanation)
        layout.addWidget(self.list)
        layout.addLayout(row)
        layout.addWidget(self.problem)
        layout.addWidget(buttons)
        self.add_button.clicked.connect(self.add_typed)
        self.entry.returnPressed.connect(self.add_typed)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.editable = editable
        if not editable:  # an unnamed group *is* the people iOS listed: only a number choice may be added
            self.entry.setPlaceholderText("Someone has several numbers? Type the one to use")
            for i in range(self.list.count()):
                name = self.list.item(i).data(Qt.UserRole)
                self.list.item(i).setText(_row_text(name, book, False, self.names(include_unticked=True)))

    def _add_row(self, name: str, editable: bool = True) -> None:
        row = QListWidgetItem(_row_text(name, self.book, name_key(person(name)) in self.new))
        row.setData(Qt.UserRole, name)
        selectable = Qt.ItemIsEnabled | Qt.ItemIsSelectable  # select someone to set the address to use
        row.setFlags((selectable | Qt.ItemIsUserCheckable) if editable else selectable)
        row.setCheckState(Qt.Checked)
        self.list.addItem(row)

    def add_typed(self) -> bool:
        name = " ".join(self.entry.text().split())
        if not name:
            return False
        address = address_of(name)
        row = self._row_for(address)
        if address and row is not None:
            return self._choose(row, address)
        if not self.editable:  # an unnamed group *is* its listed people: no one new
            self.problem.setText("Select the person first, then type the number or email to use for them.")
            return False
        if name_key(name) in {name_key(person(n)) for n in self.names(include_unticked=True)}:
            self.problem.setText(f"{name} is already in the list.")
            return False
        number, why = address_for(name, self.book)
        if number is None:
            self.problem.setText(f"Can't add: {why}. Try their number or email instead.")
            return False
        self._add_row(self._as_contact(address or name), self.editable)  # addresses kept in one form
        self._done()
        return True

    def _as_contact(self, entry: str) -> str:
        """A bare number saved for exactly one contact becomes that contact, reached at that number."""
        number = typed_number(entry)
        owner = self.book.name_for_number(number) if number and self.book is not None else None
        return member_choice(owner, number) if owner else entry

    def _row_for(self, address: str | None) -> QListWidgetItem | None:
        """The person a typed address is for: the selected row, else the listed contact owning that number."""
        if address is None:
            return None
        selected = self.list.selectedItems()
        if selected:
            return selected[0]
        owner = self.book.name_for_number(address) if self.book is not None and typed_number(address) else None
        rows = (self.list.item(i) for i in range(self.list.count()))
        return next((r for r in rows if owner and name_key(person(r.data(Qt.UserRole))) == name_key(owner)), None)

    def _choose(self, row: QListWidgetItem, address: str) -> bool:
        name = person(row.data(Qt.UserRole))
        if address_of(name):
            self.problem.setText(f"{name} is already an address; add the other one as its own person.")
            return False
        entry = member_choice(name, address)
        row.setData(Qt.UserRole, entry)
        row.setText(_row_text(entry, self.book, name_key(name) in self.new))
        self._done()
        return True

    def _done(self) -> None:
        self.entry.clear()
        self.problem.clear()
        self.list.clearSelection()

    def names(self, include_unticked: bool = False) -> list[str]:
        rows = (self.list.item(i) for i in range(self.list.count()))
        return [r.data(Qt.UserRole) for r in rows if include_unticked or r.checkState() == Qt.Checked]


class GroupSetupDialog(QDialog):
    def __init__(self, own_number: str | None, keyword: str):
        super().__init__()
        self.setWindowTitle("Group replies")
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.number = QLineEdit(own_number or "", placeholderText="Your own iPhone number")
        steps = SHORTCUT_STEPS.format(keyword=keyword, pattern=SHORTCUT_PATTERN.format(keyword=keyword))
        self.steps = QLabel(steps, textFormat=Qt.PlainText, wordWrap=True,
                            textInteractionFlags=Qt.TextSelectableByMouse)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        layout = QVBoxLayout(self)
        layout.addWidget(self.steps)
        layout.addWidget(self.number)
        layout.addWidget(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
