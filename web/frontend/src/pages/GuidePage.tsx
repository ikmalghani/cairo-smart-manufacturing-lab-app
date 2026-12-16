import { BookOpen, ExternalLink } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

/** Section ids on the Guide page, keyed by the console route they describe. */
export const GUIDE_SECTIONS: Record<string, string> = {
  "/": "connect",
  "/station": "station",
  "/capture": "capture",
  "/skus": "skus",
  "/waves": "waves",
  "/models": "models",
  "/inference": "inference",
  "/connect": "connect",
  "/mqtt": "mqtt",
};

/** Small "Guide" link for a page header. Jumps to that page's section on the Guide page. */
export function GuideLink({ section, className = "" }: { section: string; className?: string }) {
  return (
    <Link
      to={"/guide#" + section}
      title="Open the guide for this page"
      className={"press inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[8px] px-2 text-[13px] text-secondary hover:text-ink " + className}
    >
      <BookOpen size={16} strokeWidth={1.5} />
      Guide
    </Link>
  );
}

type Task = { title: string; steps: ReactNode[] };

type Section = {
  id: string;
  title: string;
  route?: string;
  purpose: ReactNode;
  tasks: Task[];
};

function B({ children }: { children: ReactNode }) {
  return <span className="font-medium text-ink">{children}</span>;
}

function Code({ children }: { children: ReactNode }) {
  return <code className="num rounded-[4px] bg-raised px-1.5 py-0.5 text-[12px] text-ink">{children}</code>;
}

const SECTIONS: Section[] = [
  {
    id: "connect",
    title: "Connect",
    route: "/connect",
    purpose: "Connection settings for the Pi agent, the WMS / MQTT broker and the WMS web login, and pushing the config to the Pi.",
    tasks: [
      {
        title: "Connect to the Pi",
        steps: [
          <>Under Raspberry Pi agent, enter <B>Host</B> and <B>Port</B>. <B>API token</B> is optional.</>,
          <>Press <B>Test Pi connection</B>. The result lists the camera, format, stacklight, DHT11 and mode.</>,
        ],
      },
      {
        title: "Set up the broker",
        steps: [
          <>Under WMS / MQTT server, enter <B>Broker host</B>, <B>Port</B>, <B>Username</B> and <B>Password</B>.</>,
          <><B>Identify delay</B> is how many seconds the responder waits before grabbing a frame.</>,
          <>Press <B>Test broker connection</B>.</>,
        ],
      },
      {
        title: "Save and push",
        steps: [
          <>Press <B>Save connection</B> to keep the settings on the station.</>,
          <>Press <B>Push config to Pi</B>. It sends the broker settings, topics, identify delay, worker settings, selected model and SKU list to the Pi.</>,
          <>The Push state at the top reads <B>Up to date</B> or <B>Not pushed</B>, with the parts that differ.</>,
        ],
      },
      {
        title: "Set up the WMS web login",
        steps: [
          <>Under WMS web login, enter <B>WMS address</B>, <B>Username</B> and <B>Password</B>, then press <B>Save connection</B>.</>,
          <>Press <B>Test WMS login</B>.</>,
          <>Create in WMS, Push to ASM and the WMS column on SKU database use this login.</>,
          <><B>Push to ASM</B> here opens the same dialog as on SKU database.</>,
        ],
      },
    ],
  },
  {
    id: "station",
    title: "Station",
    route: "/station",
    purpose: "The live view of the station: the camera with detection boxes, the stacklight and the DHT11 temperature and humidity.",
    tasks: [
      {
        title: "Switch between UI mode and Responder mode",
        steps: [
          <>Use the <B>UI mode</B> / <B>Responder mode</B> switch at the top right of the Live camera panel.</>,
          <>In responder mode the Pi answers ASM NOREAD messages by scoring a camera frame on the inference worker.</>,
          <>The top bar shows <B>Responder armed</B> or <B>UI mode</B>.</>,
        ],
      },
      {
        title: "Control the stacklight",
        steps: [
          <>Use the <B>Red</B>, <B>Amber</B>, <B>Green</B> and <B>Buzzer</B> switches.</>,
          <><B>Blink</B> flashes the lamps. <B>All off</B> turns everything off.</>,
          <>If the panel says the stacklight was not found, the controls stay disabled and the reason is shown.</>,
        ],
      },
      {
        title: "Read the sensors",
        steps: [
          <>The DHT11 panel shows temperature and humidity, with a history chart below.</>,
          <>Anything missing stays empty and names what was not found, for example <B>Camera not found: /dev/video0</B>.</>,
        ],
      },
    ],
  },
  {
    id: "capture",
    title: "Capture & train",
    route: "/capture",
    purpose: "Capture frames of a product, draw a box around the product in each frame, and train the detection model on the boxed frames.",
    tasks: [
      {
        title: "Choose or create the product",
        steps: [
          <>Pick the product under <B>Existing SKU</B>.</>,
          <>For a new product, fill in <B>SKU</B>, <B>Product name</B>, <B>Barcode</B> and <B>UOM</B> under New SKU, then press <B>Create SKU</B>.</>,
          <><B>Create in WMS</B> under the selected SKU adds it to the WMS. It is shown when the product has no stored WMS item id.</>,
        ],
      },
      {
        title: "Capture and mark frames",
        steps: [
          <>Put the product in front of the camera and press <B>Capture frame</B>.</>,
          <>Under Captured frames, open a frame. The Mark the product editor opens.</>,
          <>Drag to draw the box around the product, or click two opposite corners. Drag the box to move it, and drag a corner to resize it.</>,
          <>The box saves automatically after you draw, move, resize or delete it. The status at the bottom shows <B>Saving…</B>, <B>Saved</B>, or <B>Couldn't save, retrying</B> with <B>Retry</B>.</>,
          <>To adjust a box, drag one of its four corner handles. The opposite corner stays in place. Drag the box to move it.</>,
          <>Use the previous and next arrows to move through the frames. Any change still waiting is saved before the frame changes.</>,
          <><B>Delete box</B> removes the box. <B>Delete frame</B> removes the frame (also the bin icon on a thumbnail).</>,
          <>Each thumbnail shows <B>Boxed</B> or <B>Not boxed</B>. Only boxed frames are used for training.</>,
          <><B>Upload dataset</B> adds images to the selected product. Choose jpg or png images, or a .zip. A zip can be a YOLO dataset (images and labels folders, optionally data.yaml or classes.txt) or just images.</>,
          <>A YOLO label gives the frame its box. If a label file has several boxes, the box whose class matches the product is used, otherwise the largest. Images without labels come in not boxed. Duplicates and files that are not images are skipped. The result says how many were added, boxed and skipped.</>,
          <><B>Grow dataset</B> makes copies of the boxed frames with small changes: flip, small rotation, scale and shift, brightness, contrast, colour, blur and noise. The box moves with the image. Choose 2, 3 or 5 copies per frame (default 3). It runs in the background, and the button shows the progress, for example <B>Growing 12 of 90</B>.</>,
          <>Copies are tagged <B>Copy</B> and are not used to make more copies. <B>Remove copies</B> deletes all copies of the product. Deleting an original frame also deletes its copies. Uploaded and copied frames are used for training like captured frames.</>,
          <>The README suggests about 30 to 50 labelled frames per product before the model is useful.</>,
        ],
      },
      {
        title: "Train (fine-tunes the active model)",
        steps: [
          <>Press <B>Train</B> followed by the active model name. The dialog title is Train the active model.</>,
          <>Check the summary in the dialog and press <B>Train</B>.</>,
          <>Training uses every annotated SKU and continues the active model. The result keeps the same name. The old file is kept as a backup, made only after training succeeds.</>,
          <>When it finishes, the panel shows <B>Backup kept as</B> and the backup name.</>,
        ],
      },
      {
        title: "Train from scratch",
        steps: [
          <>Press <B>Train from scratch</B>.</>,
          <>Enter a <B>Model name</B> (the default is <Code>app-trained</Code>) and press <B>Train from scratch</B>.</>,
          <>It starts from yolov8n.pt, and the finished model becomes the active model.</>,
        ],
      },
      {
        title: "Watch or stop a run",
        steps: [
          <>The Training panel shows the state, elapsed time, epoch and the live training output.</>,
          <>To stop, press <B>Cancel training</B> and confirm. Nothing is saved, and the current models stay as they are.</>,
          <>A run that prints nothing for 5 minutes is stopped and marked failed.</>,
        ],
      },
    ],
  },
  {
    id: "skus",
    title: "SKU database",
    route: "/skus",
    purpose: "The list of products the app knows: the vision label (SKU), product name, barcode, the ASM SKU code used by waves, and whether each product is in the WMS.",
    tasks: [
      {
        title: "Add, edit or delete a product",
        steps: [
          <>Press <B>Add product</B>, fill in <B>SKU</B>, <B>Product name</B>, <B>Barcode</B>, <B>UOM</B>, <B>ASM SKU</B> and <B>ASM description</B>, then press <B>Save</B>.</>,
          <>When you enter a <B>Barcode</B> in Add product or Edit, the app suggests the <B>ASM SKU</B> if the field is empty. See ASM SKU auto-fill below.</>,
          <>Press <B>Edit</B> on a row to change it.</>,
          <>To delete, press <B>Edit</B>, then <B>Delete</B>, then <B>Confirm delete</B>.</>,
          <>Use the search box to find a product by SKU, name, barcode or ASM code.</>,
        ],
      },
      {
        title: "ASM SKU auto-fill",
        steps: [
          <>The ASM SKU is the numeric WMS code the Waves page sends, such as <Code>140140</Code>. It is not the vision label.</>,
          <>In Add product or Edit, enter the <B>Barcode</B>. If <B>ASM SKU</B> is empty, the app fills it in when it can.</>,
          <>If the latest WMS sync in the MQTT log lists that barcode, the ASM SKU is taken from it. The hint under the field says <B>From the latest WMS sync in the MQTT log.</B></>,
          <>Otherwise, if the barcode is in the WMS item list, the code is worked out from the WMS item id, but only when that rule matches every code the ASM already has. The hint says <B>Worked out from the WMS id</B>.</>,
          <>If the barcode is not in the WMS yet, the field stays blank and the hint says <B>Filled in after Create in WMS</B>. After Create in WMS succeeds, the ASM SKU fills in if it is still empty.</>,
          <>If the WMS could not be checked, or the code could not be worked out, the field stays blank and the hint says why.</>,
          <>A value you type, or one already saved on the product, is never overwritten. Clear the field to let the app suggest a code again.</>,
        ],
      },
      {
        title: "Export or import products",
        steps: [
          <><B>Export JSON</B> downloads <Code>utm-skus.json</Code>. <B>Export CSV</B> downloads a CSV file.</>,
          <><B>Import</B> loads a JSON or CSV file and adds or updates products.</>,
        ],
      },
      {
        title: "Check the WMS column",
        steps: [
          <>The WMS column looks up each product's barcode in the WMS.</>,
          <><B>In WMS (#id)</B> means the WMS has it. <B>In ASM list</B> means the latest WMS sync sent to the ASM includes it.</>,
          <><B>Create in WMS</B> only appears when the check worked and the WMS does not have that barcode.</>,
          <><B>No barcode</B> means the product has no barcode to look up. <B>Not checked</B> or a WMS not checked note means the WMS could not be read.</>,
          <><B>Refresh</B> checks the WMS again straight away.</>,
        ],
      },
      {
        title: "Create a product in the WMS",
        steps: [
          <>Set up the WMS web login on Connect first.</>,
          <>Press <B>Create in WMS</B> on the row.</>,
          <>Check <B>WMS SKU code</B>, <B>Description</B> and <B>Category id</B> (1 is Processed Food), then press <B>Create in WMS</B>.</>,
          <>If it fails, the dialog shows the reason the WMS gave.</>,
          <>Nothing is published on MQTT. The ASM receives the product at the next WMS sync, about every 30 minutes, or sooner with Push to ASM.</>,
        ],
      },
      {
        title: "Update in WMS",
        steps: [
          <>If you changed a product's barcode in the app, and a WMS material has the same material number as the app SKU, the row shows <B>Update in WMS</B> instead of <B>Create in WMS</B>.</>,
          <>Press <B>Update in WMS</B>. The dialog shows the WMS material and the barcode change. Press <B>Update in WMS</B> again to confirm.</>,
          <>Only the barcode is changed. If the WMS item has several SKU rows or barcodes, it refuses instead of guessing.</>,
          <>The ASM receives the change at the next WMS sync, or when you press <B>Push to ASM</B>.</>,
          <>The WMS update call is assumed and not yet confirmed. If it fails, copy the error shown and, if possible, the save request from the WMS page's Network tab.</>,
        ],
      },
      {
        title: "Pull from WMS",
        steps: [
          <>Press <B>Pull from WMS</B>.</>,
          <>It copies the ASM SKU, UOM and description from the live WMS item list, matched by barcode. The ASM SKU keeps the code from the latest WMS master when the barcode is listed there. If the WMS cannot be read, it uses the latest WMS master in the MQTT log and says so.</>,
          <>The preview shows each change from the current value to the new one, WMS barcodes not in the app, and app products with no WMS match.</>,
          <>Press <B>Apply</B>. It changes only the app: labels, names, barcodes, samples and models are not changed, and nothing is published.</>,
          <>If it says <B>No WMS barcode list in the MQTT log yet</B>, no sync has been logged yet.</>,
        ],
      },
      {
        title: "Push to ASM",
        steps: [
          <>Press <B>Push to ASM</B> (also on Connect, in the WMS web login card).</>,
          <>The dialog reads every item from the WMS and shows what would be added, removed or changed compared with the latest WMS sync. Nothing is sent yet.</>,
          <>If barcodes would be removed, tick the removal box. If existing ASM codes would change, tick <B>Change these existing ASM codes</B>.</>,
          <>Press <B>Send</B>. The dialog says whether the ASM accepted it, rejected it, or did not reply.</>,
          <>This sends the WMS's own item list to the ASM, the same full sync the WMS does itself about every 30 minutes. That WMS sync keeps running.</>,
        ],
      },
      {
        title: "Push product changes to the Pi",
        steps: [
          <>Editing or importing products marks the Pi config as not pushed. A banner with <B>Push config</B> appears at the top.</>,
          <>Press it, then press <B>Push config to Pi</B> on Connect.</>,
        ],
      },
    ],
  },
  {
    id: "new-product",
    title: "Adding a new product, end to end",
    purpose: "From a new product in the app to sending a wave for it.",
    tasks: [
      {
        title: "Steps",
        steps: [
          <>Add the product with its barcode: <B>Add product</B> on SKU database, or <B>Create SKU</B> on Capture & train.</>,
          <>In <B>Add product</B>, the <B>ASM SKU</B> fills in by itself if the barcode is already in the WMS. If not, it stays blank with the hint <B>Filled in after Create in WMS</B>.</>,
          <>Capture and box frames of it, then train (see Capture & train).</>,
          <>Press <B>Create in WMS</B> on its SKU database row. The ASM SKU then fills in if it is still empty.</>,
          <>Press <B>Push to ASM</B> and confirm with <B>Send</B>, or wait for the WMS's own sync (about every 30 minutes).</>,
          <>Check the ASM SKU on its row. If it is still empty, press <B>Pull from WMS</B> and apply to copy the code from the WMS sync.</>,
          <>Press <B>Push config to Pi</B> on Connect.</>,
          <>Send a wave for the product on Waves.</>,
        ],
      },
    ],
  },
  {
    id: "waves",
    title: "Waves",
    route: "/waves",
    purpose: "Build one order wave and send it straight to the ASM over MQTT.",
    tasks: [
      {
        title: "Build and send a wave",
        steps: [
          <>Check the top bar. It shows <B>Ack subscription ready</B> when the console is listening for the ASM reply.</>,
          <>Check <B>Wave number</B> and <B>Warehouse</B>. The wave and order numbers follow the WMS format and count from 9001 each month.</>,
          <>For each order, check <B>Order number</B>, <B>Consignee</B>, <B>Route</B> and <B>Stop</B>. The defaults are CUST-101, ALPHAA-1 and Stop A1.</>,
          <>Choose a <B>Product</B>, then set <B>Qty</B> and <B>UOM</B>. <B>Add line</B> adds another product. Only products with an ASM SKU code can be chosen.</>,
          <><B>Add order</B> adds another order to the same wave.</>,
          <>Check the Payload panel on the right.</>,
          <>Press <B>Send</B>. The dialog says <B>This publishes to the live ASM.</B> Press <B>Send</B> again to confirm.</>,
        ],
      },
      {
        title: "Read the result",
        steps: [
          <>The Result panel shows Accepted, Rejected, No reply or Failed, and the ASM message.</>,
          <>The table lists each order with its <B>Grid</B> (the basket the ASM assigned) and whether it is Complete or Open.</>,
          <>If nothing arrives within 15 seconds, it shows <B>No reply from ASM within 15 s</B>.</>,
          <>The ASM rejects a new wave while one is active, and rejects an unknown SKU.</>,
          <>The history table has <B>View</B> to open a past wave and <B>Resend as copy</B>, which fills the form with a new wave number and does not send until you press Send.</>,
        ],
      },
    ],
  },
  {
    id: "models",
    title: "Models",
    route: "/models",
    purpose: "Every model on the inference worker. The active model scores NOREAD frames and is the one that Train continues.",
    tasks: [
      {
        title: "Choose the active model",
        steps: [
          <>Find the model in the list and press <B>Set active</B>. The active one is marked <B>Active</B>.</>,
          <>Each row shows whether the model is App-trained, Imported or a Backup, its size and its classes.</>,
        ],
      },
      {
        title: "Restore a backup",
        steps: [
          <>Open the <B>Backups</B> group.</>,
          <>A backup is kept each time training replaces a model. Backups are never deleted automatically.</>,
          <>Press <B>Restore as active</B>. The backup becomes active, and the current version stays in the list.</>,
        ],
      },
      {
        title: "Import a model",
        steps: [
          <>Under Import a model, choose a file with <B>Choose .pt</B>.</>,
          <>Check the <B>Model name</B> and press <B>Import</B>.</>,
          <>An import is refused if that name is already taken, so nothing is overwritten.</>,
        ],
      },
    ],
  },
  {
    id: "inference",
    title: "Inference",
    route: "/inference",
    purpose: "Where NOREAD frames are scored: the LAN inference worker. If the worker does not answer, the responder publishes a no read.",
    tasks: [
      {
        title: "Set the worker",
        steps: [
          <>Enter the <B>Worker URL</B>.</>,
          <>Set <B>Confidence</B> (default 0.40) and <B>Request timeout</B> (default 2500 ms).</>,
          <>Press <B>Save</B>.</>,
          <>The new worker URL, confidence and timeout reach the Pi with <B>Push config to Pi</B> on Connect.</>,
        ],
      },
      {
        title: "Test the worker",
        steps: [
          <>Press <B>Test connection and benchmark</B>.</>,
          <>The Benchmark panel shows the round trip in ms, the status, device, loaded model and path.</>,
        ],
      },
    ],
  },
  {
    id: "mqtt",
    title: "MQTT log",
    route: "/mqtt",
    purpose: "A record of the messages on the broker. The console listens to every topic and never publishes from this page.",
    tasks: [
      {
        title: "Find messages",
        steps: [
          <>Pick a topic from the list on the left, or choose <B>All topics</B>.</>,
          <>Or filter by <B>Topic</B>, <B>Payload text</B>, <B>From</B>, <B>To</B> and <B>Correlation id</B>, then press <B>Apply</B>.</>,
          <>Select a row to read its payload. <B>Show related</B> lists the messages with the same correlation id.</>,
          <><B>Pause</B> stops the list updating. <B>Resume</B> starts it again.</>,
        ],
      },
      {
        title: "Export and retention",
        steps: [
          <><B>Export CSV</B> and <B>Export JSONL</B> download the filtered messages.</>,
          <>The <B>Listener</B> switch turns logging on or off.</>,
          <>Set <B>Keep days</B> and <B>Maximum rows</B>, then press <B>Save retention</B>.</>,
        ],
      },
    ],
  },
  {
    id: "update",
    title: "Updating the app",
    purpose: "Get the latest version of the console and the inference worker.",
    tasks: [
      {
        title: "Run the update",
        steps: [
          <>On the GPU workstation, run <Code>cd ~/cairo-smart-manufacturing-lab-app && ./update.sh</Code>.</>,
          <>It pulls, rebuilds, restarts and checks the worker.</>,
          <>It asks only when it needs a choice, for example when a training run is in progress. It then shows a numbered menu with a short description of each option. Press Enter for the first option.</>,
        ],
      },
    ],
  },
];

export function GuidePage() {
  const { hash } = useLocation();

  useEffect(() => {
    const id = hash.replace(/^#/, "");
    if (!id) {
      document.getElementById("guide-top")?.scrollIntoView();
      return;
    }
    document.getElementById(id)?.scrollIntoView({ block: "start" });
  }, [hash]);

  return (
    <div id="guide-top" className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[240px_minmax(0,1fr)]">
      <nav aria-label="Guide contents" className="panel flex flex-col gap-1 p-3 xl:sticky xl:top-0">
        <div className="flex items-center gap-2 px-3 pb-2 pt-1">
          <BookOpen size={16} strokeWidth={1.5} />
          <span className="font-medium">Guide</span>
        </div>
        {SECTIONS.map((section) => (
          <a
            key={section.id}
            href={"/guide#" + section.id}
            onClick={(event) => {
              event.preventDefault();
              window.history.replaceState(null, "", "/guide#" + section.id);
              document.getElementById(section.id)?.scrollIntoView({ block: "start" });
            }}
            className="press rounded-[8px] px-3 py-2 text-[13px] text-secondary hover:bg-raised hover:text-ink"
          >
            {section.title}
          </a>
        ))}
      </nav>

      <div className="flex min-w-0 flex-col gap-4">
        <section className="panel p-5">
          <h1 className="font-medium">Guide</h1>
          <p className="mt-2 max-w-2xl text-secondary">
            Step-by-step help for each page of the console. Every page also has a Guide link in its header that opens its section here.
          </p>
        </section>
        {SECTIONS.map((section) => (
          <section key={section.id} id={section.id} className="panel flex scroll-mt-4 flex-col gap-5 p-5" aria-labelledby={section.id + "-title"}>
            <div>
              <div className="flex flex-wrap items-center gap-3">
                <h2 id={section.id + "-title"} className="font-medium">
                  {section.title}
                </h2>
                {section.route ? (
                  <Link to={section.route} className="press inline-flex items-center gap-1.5 text-[13px] text-secondary hover:text-ink">
                    <ExternalLink size={16} strokeWidth={1.5} />
                    Open page
                  </Link>
                ) : null}
              </div>
              <p className="mt-2 max-w-2xl text-secondary">{section.purpose}</p>
            </div>
            {section.tasks.map((task) => (
              <div key={task.title}>
                <h3 className="mb-2 text-[13px] font-medium text-ink">{task.title}</h3>
                <ol className="flex max-w-2xl list-decimal flex-col gap-1.5 pl-5 text-secondary marker:text-muted">
                  {task.steps.map((step, index) => (
                    <li key={index} className="pl-1">
                      {step}
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </section>
        ))}
      </div>
    </div>
  );
}
