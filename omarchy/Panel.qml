import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Ui
import "Model.js" as Model

// Fireflies on the bar.
//
// The daemon owns the truth and writes it to
// ~/.local/state/fireflies-desk/state.json; this applet watches that file and
// never talks to Fireflies itself. Every action shells out to the same
// `fireflies-desk` CLI the web app uses, so the ledger stays consistent no
// matter which surface you touch.
Panel {
  id: root

  moduleName: "contra.fireflies"
  ipcTarget: "contra.fireflies"
  manageIpc: true

  property var st: Model.emptyState()
  property bool daemonActive: false
  property bool working: false
  property bool cursorActive: false
  property int focusIndex: 0
  property double nowMs: Date.now()

  readonly property color fg: bar ? bar.foreground : Color.foreground
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property string home: {
    var value = Quickshell.env("HOME")
    return value && value.length > 0 ? value : "/home/" + Quickshell.env("USER")
  }
  readonly property int maxRows: {
    var configured = settings && settings.maxRows ? Number(settings.maxRows) : 8
    return Math.max(3, Math.min(20, isNaN(configured) ? 8 : configured))
  }
  readonly property bool hideWhenEmpty: !!(settings && settings.hideWhenEmpty)
  readonly property var rows: (st.meetings || []).slice(0, maxRows)
  readonly property int actionCount: 3
  readonly property int controlCount: rows.length + actionCount

  visible: !hideWhenEmpty || st.unseen > 0
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  function run(args) {
    if (actionProc.running) return
    root.working = true
    actionProc.command = Model.cli(args)
    actionProc.running = true
  }

  function checkNow() { run(["poll"]) }
  function markAllSeen() { run(["seen", "--all"]) }
  function openWebApp() { run(["open"]); root.close() }

  function saveMeeting(meeting) {
    if (!meeting || !meeting.id) return
    run(["download", meeting.id])
  }

  function markSeen(meeting) {
    if (!meeting || !meeting.id) return
    run(["seen", meeting.id])
  }

  function saveNewest() {
    for (var i = 0; i < st.meetings.length; i++) {
      if (!st.meetings[i].seen) return saveMeeting(st.meetings[i])
    }
    if (st.meetings.length > 0) saveMeeting(st.meetings[0])
  }

  function startDaemon() {
    if (actionProc.running) return
    root.working = true
    actionProc.command = Model.startDaemonCommand()
    actionProc.running = true
  }

  function refreshDaemon() {
    if (!daemonProc.running) daemonProc.running = true
  }

  function activateFocused() {
    if (focusIndex < rows.length) return saveMeeting(rows[focusIndex])
    var action = focusIndex - rows.length
    if (action === 0) checkNow()
    else if (action === 1) openWebApp()
    else markAllSeen()
  }

  onOpenedChanged: if (opened) {
    stateFile.reload()
    refreshDaemon()
    cursorActive = false
    focusIndex = 0
    nowMs = Date.now()
  }

  Component.onCompleted: refreshDaemon()

  FileView {
    id: stateFile
    path: root.home + "/.local/state/fireflies-desk/state.json"
    watchChanges: true
    printErrors: false
    onLoaded: root.st = Model.parseState(text())
    onFileChanged: reload()
    onLoadFailed: root.st = Model.emptyState()
  }

  Process {
    id: daemonProc
    command: Model.daemonCommand()
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.daemonActive = String(text).trim() === "active"
    }
  }

  Process {
    id: actionProc
    onExited: {
      root.working = false
      Qt.callLater(stateFile.reload)
      Qt.callLater(root.refreshDaemon)
    }
  }

  // Keeps "checked 4 min ago" honest while the panel sits open, and keeps the
  // daemon state fresh without polling hard when nobody is looking.
  Timer {
    interval: root.opened ? 2000 : 30000
    running: true
    repeat: true
    onTriggered: {
      root.nowMs = Date.now()
      root.refreshDaemon()
    }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: Model.glyph(root.st, root.daemonActive)
    active: root.st.unseen > 0 && root.daemonActive
    dimmed: !root.daemonActive || !root.st.keyConfigured
    useActiveColor: true
    tooltipText: root.nowMs > 0 ? Model.tooltip(root.st, root.daemonActive) : ""
    onPressed: function(b) {
      if (b === Qt.RightButton) root.saveNewest()
      else if (b === Qt.MiddleButton) root.checkNow()
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(420))
    contentHeight: panel.fittedContentHeight(column.implicitHeight)

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      onMoveRequested: function(dx, dy) {
        root.cursorActive = true
        var delta = dy !== 0 ? dy : dx
        root.focusIndex = Math.max(0, Math.min(root.controlCount - 1, root.focusIndex + delta))
      }
      onActivateRequested: if (root.cursorActive) root.activateFocused()
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Column {
        id: column
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(12)

        PanelHero {
          title: "Fireflies"
          meta: root.nowMs > 0 ? Model.heroMeta(root.st, root.daemonActive) : ""
          detail: Model.heroDetail(root.st, root.daemonActive)
          foreground: root.fg
          fontFamily: root.fontFamily
          iconComponent: Component {
            Text {
              width: Style.font.display
              height: Style.font.display
              text: Model.glyph(root.st, root.daemonActive)
              color: root.st.unseen > 0 && root.daemonActive
                ? (root.bar ? root.bar.urgent : Color.urgent)
                : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.display
              horizontalAlignment: Text.AlignHCenter
              verticalAlignment: Text.AlignVCenter
            }
          }
        }

        PanelSeparator { foreground: root.fg }

        // Nothing to show: say why, and offer the one thing that fixes it.
        Column {
          width: parent.width
          spacing: Style.space(10)
          visible: !root.daemonActive || !root.st.keyConfigured || root.rows.length === 0

          Text {
            width: parent.width
            wrapMode: Text.WordWrap
            color: Qt.darker(root.fg, 1.35)
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
            text: !root.daemonActive
              ? "The fireflies-desk service is not running. Start it to watch for new recordings."
              : (!root.st.keyConfigured
                ? "No Fireflies API key yet. Open the web app to paste one — it is verified before it is saved."
                : "No meetings in the lookback window yet. Check now, or widen it in the web app.")
          }

          Button {
            width: parent.width
            visible: !root.daemonActive
            text: "Start the service"
            iconText: "󰐊"
            bordered: true
            leftAlign: true
            foreground: root.fg
            fontFamily: root.fontFamily
            onClicked: root.startDaemon()
          }
        }

        PanelSectionHeader {
          visible: root.rows.length > 0
          text: root.st.unseen > 0 ? "NEW AND RECENT" : "RECENT MEETINGS"
          foreground: root.fg
          fontFamily: root.fontFamily
        }

        Repeater {
          model: root.rows

          Button {
            required property var modelData
            required property int index

            width: parent.width
            text: Model.rowLabel(modelData)
            iconText: Model.rowIcon(modelData)
            tooltipText: Model.rowTooltip(modelData)
            bordered: true
            leftAlign: true
            fontSize: Style.font.bodySmall
            active: !modelData.seen
            hasCursor: root.cursorActive && root.focusIndex === index
            foreground: root.fg
            fontFamily: root.fontFamily
            onClicked: root.saveMeeting(modelData)
            onRightClicked: root.markSeen(modelData)
            onHovered: function(isHovered) {
              if (!isHovered) return
              root.cursorActive = true
              root.focusIndex = index
            }
          }
        }

        PanelSeparator { foreground: root.fg }

        Button {
          width: parent.width
          text: root.working ? "Working…" : "Check now"
          iconText: "󰑐"
          bordered: true
          leftAlign: true
          foreground: root.fg
          fontFamily: root.fontFamily
          hasCursor: root.cursorActive && root.focusIndex === root.rows.length
          onClicked: root.checkNow()
          onHovered: function(isHovered) {
            if (isHovered) { root.cursorActive = true; root.focusIndex = root.rows.length }
          }
        }

        Button {
          width: parent.width
          text: root.st.keyConfigured ? "Open web app" : "Set up API key"
          iconText: "󰖟"
          bordered: true
          leftAlign: true
          foreground: root.fg
          fontFamily: root.fontFamily
          hasCursor: root.cursorActive && root.focusIndex === root.rows.length + 1
          onClicked: root.openWebApp()
          onHovered: function(isHovered) {
            if (isHovered) { root.cursorActive = true; root.focusIndex = root.rows.length + 1 }
          }
        }

        Button {
          width: parent.width
          visible: root.st.unseen > 0
          text: "Mark all seen"
          iconText: "󰄬"
          bordered: true
          leftAlign: true
          foreground: root.fg
          fontFamily: root.fontFamily
          hasCursor: root.cursorActive && root.focusIndex === root.rows.length + 2
          onClicked: root.markAllSeen()
          onHovered: function(isHovered) {
            if (isHovered) { root.cursorActive = true; root.focusIndex = root.rows.length + 2 }
          }
        }

        Text {
          width: parent.width
          visible: root.st.downloadDir !== ""
          wrapMode: Text.WrapAnywhere
          maximumLineCount: 2
          elide: Text.ElideMiddle
          color: Qt.darker(root.fg, 1.5)
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          text: "Saving to " + root.st.downloadDir
        }
      }
    }
  }
}
