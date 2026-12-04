const svgTag = (tag, attrs = {}) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
};

export default function ({parentElement, data, setTriggerValue}) {
    const svg = parentElement.querySelector("svg");
    const toolbar = parentElement.querySelector(".map-tools");
    const legend = parentElement.querySelector(".map-legend");
    const scaleBar = parentElement.querySelector(".scale-bar");
    const scaleLabel = parentElement.querySelector(".scale-label");
    svg.classList.toggle("compact", data.compact);
    if (!data.features.length) return;
    const points = data.features.flatMap(feature => feature.ring);
    data.extents.forEach(({bounds}) => points.push(bounds.slice(0, 2), bounds.slice(2, 4)));
    const east = points.map(point => point[0]);
    const north = points.map(point => point[1]);
    // Translate the metre origin for drawing and flip the north axis. Neither changes shape or scale.
    const minX = Math.min(...east);
    const maxY = Math.max(...north);
    const width = Math.max(1, Math.max(...east) - minX);
    const height = Math.max(1, maxY - Math.min(...north));
    const pad = Math.max(width, height) * 0.065;
    const initial = [-pad, -pad, width + 2 * pad, height + 2 * pad];
    const state = svg.camera?.revision === data.revision ? svg.camera :
        {revision: data.revision, view: initial.slice(), layers: {}};
    svg.camera = state;
    const updateScale = () => {
        const pixelsPerMetre = svg.getScreenCTM()?.a;
        if (!pixelsPerMetre) return;
        const target = 74 / pixelsPerMetre;
        const magnitude = 10 ** Math.floor(Math.log10(target));
        const multiplier = [5, 2, 1].find(value => value * magnitude <= target) || 1;
        const distance = multiplier * magnitude;
        scaleBar.style.width = (distance * pixelsPerMetre) + "px";
        scaleLabel.textContent = distance + " m";
    };
    const fit = () => {
        svg.setAttribute("viewBox", state.view.join(" "));
        updateScale();
        for (const dot of svg.querySelectorAll("circle")) {
            dot.setAttribute("r", Math.max(state.view[2], state.view[3]) * 0.0045);
        }
    };
    const relative = ([x, y]) => [x - minX, maxY - y];

    svg.replaceChildren();
    for (const {bounds, style} of data.extents) {
        const [xmin, ymin, xmax, ymax] = bounds;
        svg.append(svgTag("rect", {
            x: xmin - minX, y: maxY - ymax, width: xmax - xmin, height: ymax - ymin,
            class: style, "data-layer": style,
        }));
    }
    const selected = [];
    data.features.forEach((feature, index) => {
        const active = feature.id === data.selected;
        const polygon = svgTag("polygon", {
            points: feature.ring.map(pair => relative(pair).join(",")).join(" "),
            class: ["footprint", feature.style, active ? "selected" : ""].join(" "),
            tabindex: 0, role: "button", "aria-pressed": active, "aria-label": feature.id,
            "data-layer": feature.style === "excluded" ? "excluded" : "footprint",
        });
        if (feature.fill) polygon.style.fill = feature.fill;
        const title = svgTag("title");
        title.textContent = feature.id + " · " + feature.label;
        polygon.append(title);
        const choose = () => setTriggerValue("selected", {revision: data.revision, index});
        polygon.onclick = () => {
            if (!dragged) choose();
        };
        polygon.onkeydown = event => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                choose();
            }
        };
        if (active) selected.push(polygon);
        else svg.append(polygon);
    });
    svg.append(...selected);
    for (const feature of data.features) {
        if (feature.centroid) {
            const [cx, cy] = relative(feature.centroid);
            svg.append(svgTag("circle", {cx, cy, class: "centroid", "data-layer": "centroid"}));
        }
    }
    toolbar.querySelectorAll("label").forEach(node => node.remove());
    for (const {name, label, shown} of data.layers) {
        const control = document.createElement("label");
        control.className = "layer";
        const input = document.createElement("input");
        input.type = "checkbox";
        input.checked = state.layers[name] ?? shown;
        const sync = () => {
            state.layers[name] = input.checked;
            for (const node of svg.querySelectorAll("[data-layer]")) {
                if (node.dataset.layer === name) node.style.display = input.checked ? "" : "none";
            }
        };
        input.onchange = sync;
        control.append(input, document.createTextNode(label));
        toolbar.append(control);
        sync();
    }
    legend.replaceChildren();
    for (const item of data.legend) {
        const entry = document.createElement("span");
        const swatches = document.createElement("i");
        swatches.className = "swatches";
        for (const fill of item.fills || [item.fill]) {
            const mark = document.createElement("i");
            mark.className = "swatch " + (item.style || "");
            if (fill) mark.style.backgroundColor = fill;
            swatches.append(mark);
        }
        entry.append(swatches, document.createTextNode(item.label));
        legend.append(entry);
    }

    const zoom = (factor, x, y) => {
        const [left, top, w, h] = state.view;
        const scale = Math.min(4 * initial[2] / w, Math.max(initial[2] / (18 * w), factor));
        state.view = [x - (x - left) * scale, y - (y - top) * scale, w * scale, h * scale];
        fit();
    };
    const cursor = event => new DOMPoint(event.clientX, event.clientY).matrixTransform(svg.getScreenCTM().inverse());
    const wheel = event => {
        event.preventDefault();
        const point = cursor(event);
        zoom(event.deltaY < 0 ? 0.84 : 1.19, point.x, point.y);
    };
    svg.addEventListener("wheel", wheel, {passive: false});
    for (const button of toolbar.querySelectorAll("button")) {
        button.onclick = () => {
            const mode = button.dataset.zoom;
            const [left, top, w, h] = state.view;
            if (mode === "reset") { state.view = initial.slice(); fit(); }
            else zoom(mode === "in" ? 0.78 : 1.28, left + w / 2, top + h / 2);
        };
    }

    let start = null;
    let dragged = false;
    svg.onpointerdown = event => {
        if (event.button !== 0) return;
        dragged = false;
        start = {x: event.clientX, y: event.clientY};
    };
    svg.onpointermove = event => {
        if (!start || !event.buttons) return;
        const dx = event.clientX - start.x, dy = event.clientY - start.y;
        if (!dragged && Math.hypot(dx, dy) < 4) return;
        if (!dragged) svg.setPointerCapture(event.pointerId);
        dragged = true;
        const scale = svg.getScreenCTM().a;
        state.view[0] -= dx / scale;
        state.view[1] -= dy / scale;
        start = {x: event.clientX, y: event.clientY};
        fit();
    };
    svg.onpointerup = svg.onpointercancel = () => { start = null; };
    svg.onkeydown = event => {
        const delta = state.view[2] * 0.08;
        if (event.key === "ArrowLeft") state.view[0] -= delta;
        else if (event.key === "ArrowRight") state.view[0] += delta;
        else if (event.key === "ArrowUp") state.view[1] -= delta;
        else if (event.key === "ArrowDown") state.view[1] += delta;
        else return;
        event.preventDefault();
        fit();
    };
    fit();
    const resize = new ResizeObserver(updateScale);
    resize.observe(svg);
    return () => {
        svg.removeEventListener("wheel", wheel);
        resize.disconnect();
    };
}
