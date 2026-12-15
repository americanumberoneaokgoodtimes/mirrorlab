// mirrorlab-gpu: Vulkan compute helper for MirrorLab.py (MirrorLab v0.9.3).
//
// Runs in native Termux (bionic) so Android's Vulkan loader and the Adreno driver can load:
//   env -i LD_LIBRARY_PATH=/system/lib64 ./mirrorlab-gpu <dir-with-spv>
// The Kali (glibc) server starts it as a subprocess and talks over stdin/stdout.
//
// Protocol (all integers little-endian uint32 unless noted):
//   request : magic 'MLG1', op, then op payload
//     op 1 INFO   : no payload
//     op 2 B4POST : w, h, w2, h2, amt (float32), gauss_radius (int32), sigma (float32),
//                   then w*h*4 bytes of packed 8-bit pixels (B,G,R,x)
//     op 3 SHMOPEN: length, then that many bytes of a file path shared with the caller
//     op 4 B4POST_SHM: same 7 parameters as B4POST; the input pixels are read from offset 0 of the
//                   shared file and the w2*h2*4 output bytes are written back at offset 0
//                   (reply carries only status + length, no payload)
//     op 0 QUIT
//   reply   : status (0 ok), length in bytes, then payload (INFO: UTF-8 JSON; B4POST: w2*h2*4
//             bytes; error: UTF-8 message)
#include <vulkan/vulkan.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

static double now_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1e3 + t.tv_nsec / 1e6; }
static int timing = 0; /* MLG_TIMING=1: per-request timings on stderr */

#define MAGIC 0x31474C4Du /* "MLG1" */

static VkInstance inst;
static VkPhysicalDevice pd;
static VkDevice dev;
static VkQueue queue;
static VkPhysicalDeviceProperties props;
static VkPhysicalDeviceMemoryProperties memprops;
static VkDescriptorSetLayout dsl;
static VkPipelineLayout playout;
#define NPASS 3
static VkPipeline pipes[NPASS];
static VkDescriptorPool dpool;
static VkDescriptorSet dset;
static VkCommandPool cpool;
static VkCommandBuffer cmd;
static VkFence fence;

typedef struct { VkBuffer buf; VkDeviceMemory mem; void *ptr; VkDeviceSize size; } Buf;
static Buf bufs[5]; /* 0 in, 1 u, 2 d, 3 t, 4 out */

static char errbuf[512];

static int shm_fd = -1;
static uint8_t *shm_ptr = NULL;
static size_t shm_len = 0;

/* Map (or re-map after the caller grew it) the shared file; needs at least `need` bytes. */
static int shm_map(size_t need) {
    struct stat st;
    if (shm_fd < 0) { snprintf(errbuf, sizeof errbuf, "shared file not open"); return -1; }
    if (fstat(shm_fd, &st)) { snprintf(errbuf, sizeof errbuf, "fstat shared file failed"); return -1; }
    if ((size_t)st.st_size < need) { snprintf(errbuf, sizeof errbuf, "shared file too small (%lld < %zu)", (long long)st.st_size, need); return -1; }
    if (shm_ptr && shm_len == (size_t)st.st_size) return 0;
    if (shm_ptr) munmap(shm_ptr, shm_len);
    shm_ptr = mmap(NULL, (size_t)st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, shm_fd, 0);
    if (shm_ptr == MAP_FAILED) { shm_ptr = NULL; shm_len = 0; snprintf(errbuf, sizeof errbuf, "mmap shared file failed"); return -1; }
    shm_len = (size_t)st.st_size;
    return 0;
}
#define CK(x) do { VkResult r_ = (x); if (r_ != VK_SUCCESS) { snprintf(errbuf, sizeof errbuf, "%s failed (VkResult %d)", #x, (int)r_); return -1; } } while (0)

static int read_full(void *p, size_t n) {
    uint8_t *b = p;
    while (n) { size_t k = fread(b, 1, n, stdin); if (!k) return -1; b += k; n -= k; }
    return 0;
}
static void reply(uint32_t status, const void *data, uint32_t len) {
    fwrite(&status, 4, 1, stdout);
    fwrite(&len, 4, 1, stdout);
    if (len) fwrite(data, 1, len, stdout);
    fflush(stdout);
}
static void reply_err(const char *msg) { reply(1, msg, (uint32_t)strlen(msg)); }

static int load_spv(const char *dir, const char *name, VkShaderModule *out) {
    char path[1024];
    snprintf(path, sizeof path, "%s/%s", dir, name);
    FILE *f = fopen(path, "rb");
    if (!f) { snprintf(errbuf, sizeof errbuf, "cannot open %s", path); return -1; }
    fseek(f, 0, SEEK_END); long sz = ftell(f); rewind(f);
    uint32_t *code = malloc((size_t)sz);
    if (fread(code, 1, (size_t)sz, f) != (size_t)sz) { fclose(f); free(code); snprintf(errbuf, sizeof errbuf, "short read %s", path); return -1; }
    fclose(f);
    VkShaderModuleCreateInfo ci = { .sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = (size_t)sz, .pCode = code };
    VkResult r = vkCreateShaderModule(dev, &ci, NULL, out);
    free(code);
    if (r != VK_SUCCESS) { snprintf(errbuf, sizeof errbuf, "vkCreateShaderModule(%s) = %d", name, (int)r); return -1; }
    return 0;
}

static int init_vulkan(const char *spv_dir) {
    VkApplicationInfo app = { .sType = VK_STRUCTURE_TYPE_APPLICATION_INFO, .pApplicationName = "mirrorlab-gpu", .apiVersion = VK_API_VERSION_1_1 };
    VkInstanceCreateInfo ici = { .sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, .pApplicationInfo = &app };
    CK(vkCreateInstance(&ici, NULL, &inst));
    uint32_t nd = 0;
    CK(vkEnumeratePhysicalDevices(inst, &nd, NULL));
    if (!nd) { snprintf(errbuf, sizeof errbuf, "no Vulkan device"); return -1; }
    VkPhysicalDevice devs[8]; if (nd > 8) nd = 8;
    CK(vkEnumeratePhysicalDevices(inst, &nd, devs));
    pd = devs[0];
    for (uint32_t i = 0; i < nd; i++) { /* prefer a real GPU over a CPU (llvmpipe) device */
        VkPhysicalDeviceProperties p; vkGetPhysicalDeviceProperties(devs[i], &p);
        if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU || p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU) { pd = devs[i]; break; }
    }
    vkGetPhysicalDeviceProperties(pd, &props);
    vkGetPhysicalDeviceMemoryProperties(pd, &memprops);

    uint32_t nq = 0; vkGetPhysicalDeviceQueueFamilyProperties(pd, &nq, NULL);
    VkQueueFamilyProperties qf[16]; if (nq > 16) nq = 16;
    vkGetPhysicalDeviceQueueFamilyProperties(pd, &nq, qf);
    uint32_t qi = 0; while (qi < nq && !(qf[qi].queueFlags & VK_QUEUE_COMPUTE_BIT)) qi++;
    if (qi == nq) { snprintf(errbuf, sizeof errbuf, "no compute queue"); return -1; }
    float prio = 1.0f;
    VkDeviceQueueCreateInfo qci = { .sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, .queueFamilyIndex = qi, .queueCount = 1, .pQueuePriorities = &prio };
    VkDeviceCreateInfo dci = { .sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, .queueCreateInfoCount = 1, .pQueueCreateInfos = &qci };
    CK(vkCreateDevice(pd, &dci, NULL, &dev));
    vkGetDeviceQueue(dev, qi, 0, &queue);

    VkDescriptorSetLayoutBinding lb[5];
    for (uint32_t i = 0; i < 5; i++) lb[i] = (VkDescriptorSetLayoutBinding){ i, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL };
    VkDescriptorSetLayoutCreateInfo dlci = { .sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO, .bindingCount = 5, .pBindings = lb };
    CK(vkCreateDescriptorSetLayout(dev, &dlci, NULL, &dsl));
    VkPushConstantRange pcr = { VK_SHADER_STAGE_COMPUTE_BIT, 0, 32 };
    VkPipelineLayoutCreateInfo plci = { .sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO, .setLayoutCount = 1, .pSetLayouts = &dsl, .pushConstantRangeCount = 1, .pPushConstantRanges = &pcr };
    CK(vkCreatePipelineLayout(dev, &plci, NULL, &playout));
    for (int p = 0; p < NPASS; p++) {
        char name[32]; snprintf(name, sizeof name, "b4post_%d.spv", p);
        VkShaderModule sm;
        if (load_spv(spv_dir, name, &sm)) return -1;
        VkComputePipelineCreateInfo cpci = { .sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
            .stage = { .sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO, .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = sm, .pName = "main" },
            .layout = playout };
        CK(vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &cpci, NULL, &pipes[p]));
        vkDestroyShaderModule(dev, sm, NULL);
    }
    VkDescriptorPoolSize ps = { VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 5 };
    VkDescriptorPoolCreateInfo dpci = { .sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO, .maxSets = 1, .poolSizeCount = 1, .pPoolSizes = &ps };
    CK(vkCreateDescriptorPool(dev, &dpci, NULL, &dpool));
    VkDescriptorSetAllocateInfo dsai = { .sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO, .descriptorPool = dpool, .descriptorSetCount = 1, .pSetLayouts = &dsl };
    CK(vkAllocateDescriptorSets(dev, &dsai, &dset));
    VkCommandPoolCreateInfo cpi = { .sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = qi };
    CK(vkCreateCommandPool(dev, &cpi, NULL, &cpool));
    VkCommandBufferAllocateInfo cbai = { .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = cpool, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1 };
    CK(vkAllocateCommandBuffers(dev, &cbai, &cmd));
    VkFenceCreateInfo fci = { .sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO };
    CK(vkCreateFence(dev, &fci, NULL, &fence));
    return 0;
}

/* Memory placement per buffer: 0 input  = host-visible (CPU writes, write-combined is fine)
 *                             1-3 work  = device-local preferred (never touched by the CPU)
 *                             4 output = host-visible + host-cached (fast CPU reads) */
static const VkMemoryPropertyFlags BUF_REQUIRED[5] = {
    VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT, 0, 0, 0,
    VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT };
static const VkMemoryPropertyFlags BUF_PREFERRED[5] = {
    0, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT,
    VK_MEMORY_PROPERTY_HOST_CACHED_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT };
static int out_coherent = 1;

static uint32_t pick_memtype(uint32_t bits, VkMemoryPropertyFlags req, VkMemoryPropertyFlags pref) {
    uint32_t best = UINT32_MAX; int best_score = -1;
    for (uint32_t mt = 0; mt < memprops.memoryTypeCount; mt++) {
        VkMemoryPropertyFlags f = memprops.memoryTypes[mt].propertyFlags;
        if (!(bits & (1u << mt)) || (f & req) != req) continue;
        int score = __builtin_popcount(f & pref) * 2 + ((f & pref) == pref);
        if (score > best_score) { best = mt; best_score = score; }
    }
    return best;
}

static int ensure_buf(int idx, VkDeviceSize size) {
    Buf *b = &bufs[idx];
    if (b->size >= size) return 0;
    if (b->buf) { vkDestroyBuffer(dev, b->buf, NULL); vkFreeMemory(dev, b->mem, NULL); memset(b, 0, sizeof *b); }
    VkBufferCreateInfo bci = { .sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size, .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT };
    CK(vkCreateBuffer(dev, &bci, NULL, &b->buf));
    VkMemoryRequirements mr; vkGetBufferMemoryRequirements(dev, b->buf, &mr);
    uint32_t mt = pick_memtype(mr.memoryTypeBits, BUF_REQUIRED[idx], BUF_PREFERRED[idx]);
    if (mt == UINT32_MAX) { snprintf(errbuf, sizeof errbuf, "no suitable memory type for buffer %d", idx); return -1; }
    VkMemoryAllocateInfo mai = { .sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, .allocationSize = mr.size, .memoryTypeIndex = mt };
    CK(vkAllocateMemory(dev, &mai, NULL, &b->mem));
    CK(vkBindBufferMemory(dev, b->buf, b->mem, 0));
    VkMemoryPropertyFlags f = memprops.memoryTypes[mt].propertyFlags;
    if (f & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) CK(vkMapMemory(dev, b->mem, 0, VK_WHOLE_SIZE, 0, &b->ptr));
    if (idx == 4) out_coherent = (f & VK_MEMORY_PROPERTY_HOST_COHERENT_BIT) != 0;
    b->size = size;
    return 0;
}

static void barrier(void) {
    VkMemoryBarrier mb = { .sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER, .srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT, .dstAccessMask = VK_ACCESS_SHADER_READ_BIT };
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, 0, 1, &mb, 0, NULL, 0, NULL);
}

static int run_b4post(uint32_t w, uint32_t h, uint32_t w2, uint32_t h2, float amt, int32_t gr, float sigma) {
    VkDeviceSize n2 = (VkDeviceSize)w2 * h2;
    if (ensure_buf(0, (VkDeviceSize)w * h * 4) || ensure_buf(1, n2 * 4) || ensure_buf(2, n2 * 4) || ensure_buf(3, 16) || ensure_buf(4, n2 * 4)) return -1;
    VkDescriptorBufferInfo dbi[5];
    VkWriteDescriptorSet wr[5];
    for (int i = 0; i < 5; i++) {
        dbi[i] = (VkDescriptorBufferInfo){ bufs[i].buf, 0, VK_WHOLE_SIZE };
        wr[i] = (VkWriteDescriptorSet){ .sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET, .dstSet = dset, .dstBinding = (uint32_t)i,
            .descriptorCount = 1, .descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, .pBufferInfo = &dbi[i] };
    }
    vkUpdateDescriptorSets(dev, 5, wr, 0, NULL);
    struct { uint32_t w, h, w2, h2; float amt; int32_t gr; float sigma; uint32_t pad; } pc = { w, h, w2, h2, amt, gr, sigma, 0 };
    CK(vkResetCommandBuffer(cmd, 0));
    VkCommandBufferBeginInfo bi = { .sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT };
    CK(vkBeginCommandBuffer(cmd, &bi));
    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, playout, 0, 1, &dset, 0, NULL);
    vkCmdPushConstants(cmd, playout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof pc, &pc);
    for (int p = 0; p < NPASS; p++) {
        if (p) barrier();
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pipes[p]);
        vkCmdDispatch(cmd, (w2 + 15) / 16, (h2 + 15) / 16, 1);
    }
    VkMemoryBarrier hb = { .sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER, .srcAccessMask = VK_ACCESS_SHADER_WRITE_BIT, .dstAccessMask = VK_ACCESS_HOST_READ_BIT };
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_PIPELINE_STAGE_HOST_BIT, 0, 1, &hb, 0, NULL, 0, NULL);
    CK(vkEndCommandBuffer(cmd));
    VkSubmitInfo si = { .sType = VK_STRUCTURE_TYPE_SUBMIT_INFO, .commandBufferCount = 1, .pCommandBuffers = &cmd };
    CK(vkResetFences(dev, 1, &fence));
    CK(vkQueueSubmit(queue, 1, &si, fence));
    CK(vkWaitForFences(dev, 1, &fence, VK_TRUE, 10ull * 1000 * 1000 * 1000));
    if (!out_coherent) {
        VkMappedMemoryRange rng = { .sType = VK_STRUCTURE_TYPE_MAPPED_MEMORY_RANGE, .memory = bufs[4].mem, .offset = 0, .size = VK_WHOLE_SIZE };
        CK(vkInvalidateMappedMemoryRanges(dev, 1, &rng));
    }
    return 0;
}

int main(int argc, char **argv) {
    const char *spv_dir = argc > 1 ? argv[1] : ".";
    timing = getenv("MLG_TIMING") != NULL;
    int ok = init_vulkan(spv_dir) == 0;
    for (;;) {
        uint32_t hdr[2];
        if (read_full(hdr, 8)) break;
        if (hdr[0] != MAGIC) { reply_err("bad magic"); break; }
        uint32_t op = hdr[1];
        if (op == 0) break;
        if (op == 1) {
            char js[768];
            if (ok) {
                const char *type = props.deviceType == VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU ? "integrated_gpu"
                    : props.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU ? "discrete_gpu"
                    : props.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU ? "cpu" : "other";
                snprintf(js, sizeof js, "{\"ok\":true,\"device\":\"%s\",\"type\":\"%s\",\"api\":\"%u.%u.%u\",\"driver\":%u,\"helper\":\"mirrorlab-gpu 1.1\"}",
                    props.deviceName, type, VK_VERSION_MAJOR(props.apiVersion), VK_VERSION_MINOR(props.apiVersion),
                    VK_VERSION_PATCH(props.apiVersion), props.driverVersion);
            } else {
                snprintf(js, sizeof js, "{\"ok\":false,\"error\":\"%s\",\"helper\":\"mirrorlab-gpu 1.1\"}", errbuf);
            }
            reply(0, js, (uint32_t)strlen(js));
            continue;
        }
        if (op == 2) {
            uint32_t p[7];
            if (read_full(p, sizeof p)) break;
            uint32_t w = p[0], h = p[1], w2 = p[2], h2 = p[3];
            float amt, sigma; int32_t gr;
            memcpy(&amt, &p[4], 4); memcpy(&gr, &p[5], 4); memcpy(&sigma, &p[6], 4);
            size_t nin = (size_t)w * h * 4;
            int bad = !w || !h || !w2 || !h2 || w > 8192 || h > 8192 || w2 > 8192 || h2 > 8192 || gr < 0 || gr > 6 || !(sigma > 0);
            if (bad) { reply_err("invalid B4POST parameters"); break; } /* stream can't be resynced */
            if (!ok || ensure_buf(0, nin)) {
                /* consume the payload so the stream stays in sync, then report why */
                char sink[65536]; size_t left = nin;
                while (left) { size_t k = left < sizeof sink ? left : sizeof sink; if (read_full(sink, k)) return 1; left -= k; }
                reply_err(errbuf);
                continue;
            }
            double t0 = now_ms();
            if (read_full(bufs[0].ptr, nin)) break; /* straight into GPU-visible memory */
            double t1 = now_ms();
            if (run_b4post(w, h, w2, h2, amt, gr, sigma)) { reply_err(errbuf); continue; }
            double t2 = now_ms();
            reply(0, bufs[4].ptr, (uint32_t)((size_t)w2 * h2 * 4));
            if (timing) fprintf(stderr, "b4post %ux%u->%ux%u read %.2f gpu %.2f write %.2f ms\n", w, h, w2, h2, t1 - t0, t2 - t1, now_ms() - t2);
            continue;
        }
        if (op == 3) {
            uint32_t n;
            if (read_full(&n, 4) || n == 0 || n > 4000) break;
            char path[4096];
            if (read_full(path, n)) break;
            path[n] = 0;
            if (shm_fd >= 0) { close(shm_fd); shm_fd = -1; }
            if (shm_ptr) { munmap(shm_ptr, shm_len); shm_ptr = NULL; shm_len = 0; }
            shm_fd = open(path, O_RDWR);
            if (shm_fd < 0) { reply_err("cannot open shared file"); continue; }
            reply(0, NULL, 0);
            continue;
        }
        if (op == 4) {
            uint32_t p[7];
            if (read_full(p, sizeof p)) break;
            uint32_t w = p[0], h = p[1], w2 = p[2], h2 = p[3];
            float amt, sigma; int32_t gr;
            memcpy(&amt, &p[4], 4); memcpy(&gr, &p[5], 4); memcpy(&sigma, &p[6], 4);
            int bad = !w || !h || !w2 || !h2 || w > 8192 || h > 8192 || w2 > 8192 || h2 > 8192 || gr < 0 || gr > 6 || !(sigma > 0);
            if (bad) { reply_err("invalid B4POST parameters"); continue; } /* nothing to drain */
            size_t nin = (size_t)w * h * 4, nout = (size_t)w2 * h2 * 4;
            if (!ok) { reply_err(errbuf); continue; }
            double t0 = now_ms();
            if (shm_map(nin > nout ? nin : nout) || ensure_buf(0, nin)) { reply_err(errbuf); continue; }
            memcpy(bufs[0].ptr, shm_ptr, nin);
            double t1 = now_ms();
            if (run_b4post(w, h, w2, h2, amt, gr, sigma)) { reply_err(errbuf); continue; }
            double t2 = now_ms();
            memcpy(shm_ptr, bufs[4].ptr, nout);
            reply(0, NULL, 0); /* output is in the shared file */
            if (timing) fprintf(stderr, "b4post-shm %ux%u->%ux%u in %.2f gpu %.2f out %.2f ms\n", w, h, w2, h2, t1 - t0, t2 - t1, now_ms() - t2);
            continue;
        }
        reply_err("unknown op");
    }
    if (dev) vkDeviceWaitIdle(dev);
    return 0;
}
